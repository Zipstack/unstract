import {
  type DocumentFile,
  documentKindOf,
  documentSourceFor,
} from "@v1/lib/documents/documentSource";
import type { DocumentSource } from "@v1/lib/pdf/types";
import { useEffect, useMemo, useState } from "react";

/**
 * The document viewer's source for a fetched file, or null when there is no
 * file or the viewer can't show it. The source stays the same object while
 * the file does, so the viewer doesn't reopen it. An image is shown from an
 * object URL made for it, and the URL is revoked when the file changes or the
 * component unmounts; until it exists the image's source is null.
 */
export function useDocumentSource(
  file: DocumentFile | null,
): DocumentSource | null {
  const isImage =
    file !== null &&
    documentKindOf(file.contentType, file.name)?.kind === "image";
  const [image, setImage] = useState<{
    file: DocumentFile;
    url: string;
  } | null>(null);

  useEffect(() => {
    if (file === null || !isImage) {
      return;
    }
    const url = URL.createObjectURL(
      new Blob([file.data.slice()], { type: file.contentType }),
    );
    setImage({ file, url });
    return () => {
      URL.revokeObjectURL(url);
      setImage(null);
    };
  }, [file, isImage]);

  return useMemo(() => {
    if (file === null) {
      return null;
    }
    if (!isImage) {
      return documentSourceFor(file);
    }
    return image?.file === file ? documentSourceFor(file, image.url) : null;
  }, [file, isImage, image]);
}
