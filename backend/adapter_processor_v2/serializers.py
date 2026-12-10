import json
import logging
from typing import Any

from account_v2.serializer import UserSerializer
from connection_check.serializers import profile_status_fields
from cryptography.fernet import Fernet
from django.conf import settings
from permissions.permission import IsOwner
from rest_framework import serializers
from rest_framework.serializers import ModelSerializer, ValidationError
from tenant_account_v2.sharing_helpers import (
    serialize_group_refs,
    serialize_owner_refs,
)
from utils.exceptions import DestinationCheckUnavailable, InvalidEncryptionKey
from utils.input_sanitizer import validate_name_field, validate_no_html_tags
from utils.user_context import UserContext

from adapter_processor_v2.adapter_processor import AdapterProcessor
from adapter_processor_v2.constants import AdapterKeys
from adapter_processor_v2.deprecated_adapters import (
    get_deprecation_message,
    get_deprecation_metadata,
    is_adapter_deprecated,
)
from adapter_processor_v2.exceptions import InValidAdapterId
from adapter_processor_v2.image_output_gating import validate_image_output_allowed
from backend.constants import FieldLengthConstants as FLC
from backend.serializers import AuditSerializer
from unstract.core.network.destination import Mode, current_mode
from unstract.sdk1.adapters.blank_credentials import (
    check_blank_credentials_by_id,
    has_blank_credentials_check,
)
from unstract.sdk1.adapters.destinations import (
    check_adapter_destinations_by_id,
    destinations_unchanged,
)
from unstract.sdk1.constants import AdapterTypes
from unstract.sdk1.constants import Common as common
from unstract.sdk1.exceptions import AdapterDestinationError

from .models import AdapterInstance, UserDefaultAdapter

logger = logging.getLogger(__name__)


class TestAdapterSerializer(serializers.Serializer):
    adapter_id = serializers.CharField(max_length=FLC.ADAPTER_ID_LENGTH)
    adapter_metadata = serializers.JSONField()
    adapter_type = serializers.JSONField()


def _add_deprecation_info(rep: dict[str, Any], instance: AdapterInstance) -> bool:
    """Stamp availability keys onto ``rep``; returns whether the adapter is usable.

    The registry is consulted alongside the stored flag so a newly deprecated
    adapter reads as deprecated before its backfill migration has run.
    """
    is_available = instance.is_available and not is_adapter_deprecated(
        instance.adapter_id
    )
    rep[AdapterKeys.IS_AVAILABLE] = is_available
    rep[AdapterKeys.IS_DEPRECATED] = not is_available
    if not is_available:
        metadata = (
            get_deprecation_metadata(instance.adapter_id) or instance.deprecation_metadata
        )
        if metadata:
            rep[AdapterKeys.DEPRECATION_METADATA] = metadata
    return is_available


class BaseAdapterSerializer(AuditSerializer):
    # ``shared_groups`` is no longer an M2M on AdapterInstance — declare it
    # explicitly so ``fields = "__all__"`` continues to expose it. Share
    # mutations go through ``POST /adapter/{id}/share/`` (UN-2977 plan §B).
    shared_groups = serializers.PrimaryKeyRelatedField(many=True, read_only=True)

    class Meta:
        model = AdapterInstance
        fields = "__all__"
        # View owns uniqueness (IntegrityError->DuplicateData); drop the DRF
        # auto-validator that 400s on re-save before the view can handle it.
        validators = []
        extra_kwargs = {
            "shared_to_org": {"read_only": True},
        }

    def validate(self, data):
        data = super().validate(data)
        adapter_name = data.get("adapter_name")
        if adapter_name is not None:
            data["adapter_name"] = validate_name_field(
                adapter_name, field_name="Adapter name"
            )
        description = data.get("description")
        if description is not None:
            data["description"] = validate_no_html_tags(
                description, field_name="Description"
            )
        return data


class DefaultAdapterSerializer(serializers.Serializer):
    llm_default = serializers.CharField(max_length=FLC.UUID_LENGTH, required=False)
    embedding_default = serializers.CharField(max_length=FLC.UUID_LENGTH, required=False)
    vector_db_default = serializers.CharField(max_length=FLC.UUID_LENGTH, required=False)


class AdapterInstanceSerializer(BaseAdapterSerializer):
    """Inherits BaseAdapterSerializer.

    Used for CRUD other than listing
    """

    def validate(self, attrs: dict[str, Any]) -> dict[str, Any]:
        """Reject a deprecated adapter_id.

        Sits on the serializer rather than the create view because
        ``adapter_id`` is writable, so update/partial_update reach it too.
        """
        adapter_id = attrs.get(AdapterKeys.ADAPTER_ID)
        if is_adapter_deprecated(adapter_id):
            raise ValidationError(
                {AdapterKeys.ADAPTER_ID: get_deprecation_message(adapter_id)}
            )
        self._reject_type_mismatch(attrs)
        # A type change with no new metadata: another adapter class will read
        # the stored metadata, so check it as that class.
        instance = self.instance
        type_change = (
            instance is not None
            and adapter_id
            and adapter_id != instance.adapter_id
            and AdapterKeys.ADAPTER_METADATA_B not in attrs
        )
        guard_on = current_mode() is not Mode.OFF
        # The blank-key check runs whatever the guard's mode (UN-4757), so
        # stored metadata is read with the guard off only for a class that
        # has that check.
        blank_check = type_change and has_blank_credentials_check(adapter_id)
        if type_change and (guard_on or blank_check):
            stored = self._stored_metadata(instance)
            if stored is not None:  # unreadable metadata fails when used
                if blank_check:
                    self._check_blank_credentials(adapter_id, stored)
                if guard_on:
                    self._check_destinations(adapter_id, stored)
        return attrs

    @staticmethod
    def _check_blank_credentials(adapter_id: str, metadata: Any) -> None:
        try:
            check_blank_credentials_by_id(adapter_id, metadata)
        except ValueError as e:
            raise ValidationError({AdapterKeys.ADAPTER_METADATA: str(e)}) from e

    @staticmethod
    def _stored_metadata(instance: AdapterInstance) -> dict[str, Any] | None:
        """The stored metadata, or None when it cannot be decrypted (encrypted
        under an older key), so a save of fresh metadata can still repair it.
        """
        try:
            return instance.metadata or {}
        except InvalidEncryptionKey:
            return None

    @staticmethod
    def _check_destinations(adapter_id: str, metadata: dict[str, Any]) -> None:
        try:
            check_adapter_destinations_by_id(
                adapter_id,
                metadata,
                tenant=UserContext.get_organization_identifier() or "",
            )
        except AdapterDestinationError as e:
            if e.retryable:
                raise DestinationCheckUnavailable(str(e)) from e
            raise ValidationError({AdapterKeys.ADAPTER_METADATA: str(e)}) from e

    def _reject_type_mismatch(self, attrs: dict[str, Any]) -> None:
        """Reject an ``adapter_type`` that is not the type of ``adapter_id``.

        The create capability is chosen from ``adapter_type`` (UN-4399), so a
        mislabelled pair would let a member past "Create LLM adapters" or
        "Create other adapters". On update either field may be absent, so each
        falls back to the stored one. An id the registry does not know is left
        to the existing paths, which already fail it when it is used.
        """
        instance = self.instance
        adapter_id = attrs.get(AdapterKeys.ADAPTER_ID) or getattr(
            instance, "adapter_id", None
        )
        declared = attrs.get(AdapterKeys.ADAPTER_TYPE) or getattr(
            instance, "adapter_type", None
        )
        if not adapter_id or not declared:
            return
        try:
            actual = AdapterProcessor.get_adapter_data_with_key(
                adapter_id, AdapterKeys.ADAPTER_TYPE
            )
        except InValidAdapterId:
            return
        if actual and actual != declared:
            raise ValidationError(
                {
                    AdapterKeys.ADAPTER_TYPE: (
                        f"Adapter '{adapter_id}' has type {actual}, not {declared}."
                    )
                }
            )

    def to_internal_value(self, data: dict[str, Any]) -> dict[str, Any]:
        if data.get(AdapterKeys.ADAPTER_METADATA, None):
            adapter_id = data.get(AdapterKeys.ADAPTER_ID) or getattr(
                self.instance, "adapter_id", None
            )
            # Reject image output mode on deployments without the cloud
            # consumer plugin, before the metadata is encrypted away.
            validate_image_output_allowed(data[AdapterKeys.ADAPTER_METADATA], adapter_id)
            # Refuse a blank key that would fall back to the pod's own
            # identity (UN-4757). Independent of the destination guard's mode,
            # and, unlike the guard below, also applied to metadata resubmitted
            # unchanged: see VertexAILLMParameters.check_blank_credentials.
            if adapter_id:
                self._check_blank_credentials(
                    adapter_id, data[AdapterKeys.ADAPTER_METADATA]
                )
            # Refuse an internal destination before it is stored.
            # An edit that resubmits the stored metadata unchanged (a rename)
            # is not re-checked, as for connectors; the run-time check applies.
            # With the guard off nothing is read, so metadata that cannot be
            # decrypted can still be replaced.
            if adapter_id and current_mode() is not Mode.OFF:
                instance = self.instance
                stored = (
                    self._stored_metadata(instance)
                    if instance is not None and adapter_id == instance.adapter_id
                    else None
                )
                unchanged = stored is not None and destinations_unchanged(
                    adapter_id, data[AdapterKeys.ADAPTER_METADATA], stored
                )
                if not unchanged:
                    self._check_destinations(
                        adapter_id, data[AdapterKeys.ADAPTER_METADATA]
                    )
            encryption_secret: str = settings.ENCRYPTION_KEY
            f: Fernet = Fernet(encryption_secret.encode("utf-8"))
            json_string: str = json.dumps(data.pop(AdapterKeys.ADAPTER_METADATA))

            data[AdapterKeys.ADAPTER_METADATA_B] = f.encrypt(json_string.encode("utf-8"))

        return data

    def to_representation(self, instance: AdapterInstance) -> dict[str, str]:
        rep: dict[str, str] = super().to_representation(instance)

        rep.pop(AdapterKeys.ADAPTER_METADATA_B)
        adapter_metadata = instance.metadata

        # Hide unstract_key when use_platform_provided_unstract_key is True
        if (
            adapter_metadata.get("use_platform_provided_unstract_key") is True
            and "unstract_key" in adapter_metadata
        ):
            # Create a copy to avoid mutating the original metadata
            adapter_metadata = adapter_metadata.copy()
            # Set the unstract_key to an empty string instead of removing it
            adapter_metadata["unstract_key"] = ""

        rep[AdapterKeys.ADAPTER_METADATA] = adapter_metadata

        is_available = _add_deprecation_info(rep, instance)

        # Only retrieve context window and icon for available adapters
        # Avoid SDK calls for deprecated adapters
        if is_available:
            # Retrieve context window if adapter is a LLM
            # For other adapter types, context_window is not relevant.
            if instance.adapter_type == AdapterTypes.LLM.value:
                adapter_metadata[AdapterKeys.ADAPTER_CONTEXT_WINDOW_SIZE] = (
                    instance.get_context_window_size()
                )

            try:
                rep[common.ICON] = AdapterProcessor.get_adapter_data_with_key(
                    instance.adapter_id, common.ICON
                )
            except Exception as e:
                # Log error but don't fail serialization
                logger.warning(
                    f"Failed to retrieve icon for adapter {instance.adapter_id}: {e}"
                )
                rep[common.ICON] = None
        else:
            # For deprecated adapters, use generic warning icon
            rep[common.ICON] = "🚫"
            adapter_metadata[AdapterKeys.ADAPTER_CONTEXT_WINDOW_SIZE] = 0

        rep[AdapterKeys.ADAPTER_CREATED_BY] = instance.created_by.email

        return rep


class AdapterInfoSerializer(BaseAdapterSerializer):
    context_window_size = serializers.SerializerMethodField()

    class Meta(BaseAdapterSerializer.Meta):
        model = AdapterInstance
        fields = (
            "id",
            "adapter_id",
            "adapter_name",
            "adapter_type",
            "created_by",
            "context_window_size",
        )  # type: ignore

    def get_context_window_size(self, obj: AdapterInstance) -> int:
        return obj.get_context_window_size()


class AdapterListSerializer(BaseAdapterSerializer):
    """Inherits BaseAdapterSerializer.

    Used for listing adapters
    """

    class Meta(BaseAdapterSerializer.Meta):
        model = AdapterInstance
        fields = (
            "id",
            "adapter_id",
            "adapter_name",
            "adapter_type",
            "created_by",
            "created_at",
            "modified_at",
            "description",
            "is_friction_less",
        )  # type: ignore

    def to_representation(self, instance: AdapterInstance) -> dict[str, str]:
        rep: dict[str, str] = super().to_representation(instance)

        _add_deprecation_info(rep, instance)

        rep[common.ICON] = AdapterProcessor.get_icon(instance)

        model = instance.metadata.get("model")
        if model:
            rep["model"] = model

        # Frictionless (Unstract-provisioned) adapters mask the owner org-wide;
        # mask owner_emails too, else the Owned By column leaks the real owner.
        if instance.is_friction_less:
            rep["created_by_email"] = "Unstract"
            rep["owner_emails"] = ["Unstract"]
        else:
            rep["created_by_email"] = instance.created_by.email
            rep["owner_emails"] = instance.owner_emails()

        request = self.context.get("request")
        rep["is_owner"] = instance.is_owner(request.user) if request else False
        rep["co_owners_count"] = instance.co_owners_count()

        return rep


def _status_fields(adapter: AdapterInstance, context: dict[str, Any]) -> dict[str, Any]:
    """Stored-test keys, with the failure reason only for callers who can edit."""
    fields = profile_status_fields(adapter)
    request = context.get("request")
    # The reason can quote provider text, and viewers are kept from the settings.
    if not request or not IsOwner().has_object_permission(
        request, context.get("view"), adapter
    ):
        fields["last_failure_reason"] = None
    return fields


class AdapterInstanceWithStatusSerializer(AdapterInstanceSerializer):
    """Adapter CRUD response plus the stored connection-test status."""

    def to_representation(self, instance: AdapterInstance) -> dict[str, Any]:
        rep: dict[str, Any] = super().to_representation(instance)
        rep.update(_status_fields(instance, self.context))
        return rep


class AdapterListWithStatusSerializer(AdapterListSerializer):
    """Adapter list row plus the stored connection-test status."""

    def to_representation(self, instance: AdapterInstance) -> dict[str, Any]:
        rep: dict[str, Any] = super().to_representation(instance)
        rep.update(_status_fields(instance, self.context))
        return rep


class SharedUserListSerializer(BaseAdapterSerializer):
    """Inherits BaseAdapterSerializer.

    Used for listing adapter users
    """

    shared_users = serializers.SerializerMethodField()
    shared_groups = serializers.SerializerMethodField()
    co_owners = serializers.SerializerMethodField()
    created_by = UserSerializer()

    class Meta(BaseAdapterSerializer.Meta):
        model = AdapterInstance
        fields = (
            "id",
            "adapter_id",
            "adapter_name",
            "adapter_type",
            "created_by",
            "shared_users",
            "shared_to_org",
            "shared_groups",
            "co_owners",
        )  # type: ignore

    def get_shared_users(self, obj):
        viewers = [u for u in obj.viewers() if not u.is_service_account]
        return UserSerializer(viewers, many=True).data

    def get_shared_groups(self, obj):
        return serialize_group_refs(obj)

    def get_co_owners(self, obj):
        return serialize_owner_refs(obj)


class UserDefaultAdapterSerializer(ModelSerializer):
    class Meta:
        model = UserDefaultAdapter
        fields = "__all__"
