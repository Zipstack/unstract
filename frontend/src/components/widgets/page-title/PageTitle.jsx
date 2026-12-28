import PropTypes from "prop-types";
import { Helmet } from "react-helmet-async";
import { useLocation } from "react-router-dom";

// Cloud builds serve other Unstract products from this app too, and say which
// one through this plugin store. Without it (OSS) the app is Document Studio.
let selectedProductStore;
try {
  selectedProductStore = await import(
    "../../../plugins/store/select-product-store.js"
  );
} catch {
  // Plugin not available
}

const BRAND = "Unstract";
const DOCUMENT_STUDIO = "Unstract Document Studio";

function useIsDocumentStudio() {
  const location = useLocation();
  const useStore = selectedProductStore?.useSelectedProductStore;
  const selectedProduct = useStore?.((state) => state?.selectedProduct);
  const onApiHubPath = location.pathname.startsWith("/verticals");
  if (!useStore) {
    return !onApiHubPath;
  }
  // Until a product is chosen (sign-in, the product chooser) the tab names the
  // brand alone. Same path fallback as the top bar: API Hub pages can load
  // before a product is set.
  const product = selectedProduct || (onApiHubPath ? "verticals" : null);
  return product === "unstract";
}

// The brand suffix stays on titled pages because API Hub pages share this component.
function PageTitle({ title }) {
  const isDocumentStudio = useIsDocumentStudio();
  const fallback = isDocumentStudio ? DOCUMENT_STUDIO : BRAND;
  return (
    <Helmet>
      <title>{title ? `${title} - ${BRAND}` : fallback}</title>
    </Helmet>
  );
}

PageTitle.propTypes = {
  title: PropTypes.string,
};

export { PageTitle };
