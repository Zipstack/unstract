"""The file types offered in the UI must map to all of their extensions."""

import pytest
from unstract.core.file_operations import FileOperations


@pytest.mark.parametrize(
    ("file_type", "expected"),
    [
        ("PDF documents", {"*.pdf"}),
        ("Text documents", {"*.txt", "*.doc", "*.docx"}),
        (
            "Images",
            {
                "*.jpg",
                "*.jpeg",
                "*.png",
                "*.gif",
                "*.bmp",
                "*.tif",
                "*.tiff",
                "*.webp",
            },
        ),
    ],
)
def test_ui_file_type_maps_to_all_its_extensions(file_type, expected):
    assert set(FileOperations.valid_file_patterns([file_type])) == expected
