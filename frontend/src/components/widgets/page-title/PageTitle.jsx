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
  const selectedProduct = selectedProductStore?.useSelectedProductStore?.(
    (state) => state?.selectedProduct,
  );
  // Same fallback as the top bar: API Hub pages can load before a product is set.
  const product =
    selectedProduct ||
    (location.pathname.startsWith("/verticals") ? "verticals" : null);
  return !product || product === "unstract";
}

/*
 * A page's own title ends in the brand, whichever product it belongs to. With
 * no title the tab names the product: Document Studio, or just the brand for
 * the other products.
 */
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
