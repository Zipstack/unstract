import { spreadsheetFormatOf } from "@v1";
import { ChevronLeft, ChevronRight, FileText } from "lucide-react";
import { Button } from "@/components/ui/shims/antd-button";
import { Space } from "@/components/ui/shims/antd-layout";
import { Tag } from "@/components/ui/shims/antd-leaves";
import { Tooltip } from "@/components/ui/shims/antd-overlays";
import { Tabs } from "@/components/ui/shims/antd-structure";
import { Typography } from "@/components/ui/shims/antd-typography";
import "@react-pdf-viewer/core/lib/styles/index.css";
import "@react-pdf-viewer/default-layout/lib/styles/index.css";
import "@react-pdf-viewer/page-navigation/lib/styles/index.css";
import PropTypes from "prop-types";
import { useEffect, useRef, useState } from "react";
import { useParams } from "react-router-dom";
import "./DocumentManager.css";

import {
  base64toBlobWithMime,
  docIndexStatus,
} from "../../../helpers/GetStaticData";
import { useAxiosPrivate } from "../../../hooks/useAxiosPrivate";
import usePostHogEvents from "../../../hooks/usePostHogEvents";
import { useCustomToolStore } from "../../../store/custom-tool-store";
import { useSessionStore } from "../../../store/session-store";
import { DocumentViewer } from "../document-viewer/DocumentViewer";
import { ManageDocsModal } from "../manage-docs-modal/ManageDocsModal";
import { PdfViewer } from "../pdf-viewer/PdfViewer";
import { SheetPreview } from "../sheet-preview/SheetPreview";
import { TextViewer } from "../text-viewer/TextViewer";
import { TextViewerPre } from "../text-viewer-pre/TextViewerPre";

let items = [
  {
    key: "1",
    label: "PDF View",
  },
  {
    key: "2",
    label: "Raw View",
  },
];

// HTTP's type for bytes of unknown kind.
const UNKNOWN_TYPE = "application/octet-stream";

const viewTypes = {
  original: "ORIGINAL",
  extract: "EXTRACT",
};

// Import components for the summarize feature
let SummarizeView = null;
try {
  const svMod = await import("../../../plugins/summarize-view/SummarizeView");
  SummarizeView = svMod.SummarizeView;
  const stMod = await import("../../../plugins/summarize-tab/SummarizeTab");
  const tabLabel = stMod.tabLabel;
  if (tabLabel) {
    items.push({
      key: "3",
      label: tabLabel,
    });
  }
} catch {
  // The component will remain null of it is not available
}

// Import component for the simple prompt studio feature
let getDocumentsSps;
try {
  const mod = await import(
    "../../../plugins/simple-prompt-studio/simple-prompt-studio-api-service"
  );
  getDocumentsSps = mod.getDocumentsSps;
} catch {
  // The component will remain null of it is not available
}
let publicDocumentApi;
try {
  const mod = await import(
    "../../../plugins/prompt-studio-public-share/helpers/PublicShareAPIs"
  );
  publicDocumentApi = mod.publicDocumentApi;
} catch {
  // The component will remain null of it is not available
}
function DocumentManager({ generateIndex, handleUpdateTool, handleDocChange }) {
  const [openManageDocsModal, setOpenManageDocsModal] = useState(false);
  const [page, setPage] = useState(1);
  const [activeKey, setActiveKey] = useState("1");
  const [fileUrl, setFileUrl] = useState("");
  const [fileErrMsg, setFileErrMsg] = useState("");
  const [extractTxt, setExtractTxt] = useState("");
  const [extractErrMsg, setExtractErrMsg] = useState("");
  const [isDocLoading, setIsDocLoading] = useState(false);
  const [isExtractLoading, setIsExtractLoading] = useState(false);
  const [currDocIndexStatus, setCurrDocIndexStatus] = useState(
    docIndexStatus.yet_to_start,
  );
  const [hasMounted, setHasMounted] = useState(false);
  const {
    selectedDoc,
    listOfDocs,
    isMultiPassExtractLoading,
    details,
    indexDocs,
    isSinglePassExtractLoading,
    isSimplePromptStudio,
    isPublicSource,
    refreshRawView,
    selectedHighlight,
  } = useCustomToolStore();
  const { sessionDetails } = useSessionStore();
  const axiosPrivate = useAxiosPrivate();
  const { setPostHogCustomEvent } = usePostHogEvents();
  const { id } = useParams();
  const highlightData = selectedHighlight?.highlight || [];

  const [blobFileUrl, setBlobFileUrl] = useState("");
  const [fileData, setFileData] = useState({});
  // Tagged with its document so a late download never shows on another.
  const [sheetFile, setSheetFile] = useState(null);
  const [isSheetLoading, setIsSheetLoading] = useState(false);
  const selectedDocIdRef = useRef(selectedDoc?.document_id);
  selectedDocIdRef.current = selectedDoc?.document_id;
  // The latest spreadsheet download, shared by the repeat fetches the pane
  // makes for one document, so the file is downloaded and parsed once.
  const sheetDownloadRef = useRef(null);

  useEffect(() => {
    // Convert blob URL to an object URL
    if (fileData.blob) {
      const objectUrl = URL.createObjectURL(fileData.blob);
      setBlobFileUrl(objectUrl);

      // Clean up the URL after component unmount
      return () => URL.revokeObjectURL(objectUrl);
    }
  }, [fileData]);

  useEffect(() => {
    if (isSimplePromptStudio) {
      items = [
        {
          key: "1",
          label: (
            <Tooltip title="PDF View">
              <FileText />
            </Tooltip>
          ),
        },
        {
          key: "2",
          label: (
            <Tooltip title="Raw View">
              <FileText />
            </Tooltip>
          ),
        },
      ];
    }
  }, []);

  useEffect(() => {
    if (!hasMounted) {
      setHasMounted(true);
      return;
    }
    setExtractTxt("");
    handleFetchContent(viewTypes.extract);
  }, [refreshRawView]);

  useEffect(() => {
    setFileUrl("");
    setExtractTxt("");
    Object.keys(viewTypes).forEach((item) => {
      handleFetchContent(viewTypes[item]);
    });
  }, [selectedDoc]);

  useEffect(() => {
    if (currDocIndexStatus === docIndexStatus.done) {
      handleFetchContent(viewTypes.extract);
      setCurrDocIndexStatus(docIndexStatus.yet_to_start);
    }
  }, [currDocIndexStatus]);

  useEffect(() => {
    if (docIndexStatus.yet_to_start === currDocIndexStatus) {
      const isIndexing = indexDocs.find(
        (item) => item === selectedDoc?.document_id,
      );

      if (isIndexing) {
        setCurrDocIndexStatus(docIndexStatus.indexing);
      }
      return;
    }

    if (docIndexStatus.indexing === currDocIndexStatus) {
      const isIndexing = indexDocs.find(
        (item) => item === selectedDoc?.document_id,
      );

      if (!isIndexing) {
        setCurrDocIndexStatus(docIndexStatus.done);
      }
    }
  }, [indexDocs]);

  const handleFetchContent = (viewType) => {
    if (viewType === viewTypes.original) {
      setFileUrl("");
      setFileErrMsg("");
      setIsSheetLoading(false);
    }

    if (viewType === viewTypes.extract) {
      setExtractTxt("");
      setExtractErrMsg("");
    }

    if (!selectedDoc?.document_id) {
      return;
    }

    if (isSimplePromptStudio && getDocumentsSps) {
      handleGetDocumentsReq(getDocumentsSps, viewType);
    } else {
      handleGetDocumentsReq(getDocuments, viewType);
    }
  };

  const handleGetDocumentsReq = (getDocsFunc, viewType) => {
    const docId = selectedDoc?.document_id;
    // A reply for a document the user has left would overwrite the one they
    // moved to, or start its spreadsheet download and spinner.
    const isCurrent = () => selectedDocIdRef.current === docId;
    getDocsFunc(details?.tool_id, docId, viewType)
      .then((res) => {
        if (!isCurrent()) {
          return;
        }
        const data = res?.data || "";
        const mimeType = res?.data?.mime_type || "";
        processGetDocsResponse(data, viewType, mimeType);
      })
      .catch((err) => {
        if (isCurrent()) {
          handleGetDocsError(err, viewType);
        }
      })
      .finally(() => {
        if (isCurrent()) {
          handleLoadingStateUpdate(viewType, false);
        }
      });
  };

  const getDocuments = async (toolId, docId, viewType) => {
    let url = `/api/v1/unstract/${sessionDetails?.orgId}/prompt-studio/file/${toolId}?document_id=${docId}&view_type=${viewType}`;
    if (isPublicSource) {
      url = publicDocumentApi(id, docId, viewType);
    }

    const requestOptions = {
      url,
      method: "GET",
    };
    return axiosPrivate(requestOptions)
      .then((res) => res)
      .catch((err) => {
        throw err;
      });
  };

  const processGetDocsResponse = (data, viewType, mimeType) => {
    if (viewType === viewTypes.original) {
      if (mimeType === "application/pdf") {
        // Existing flow: base64 → blob → PdfViewer
        const base64String = data || "";
        const blob = base64toBlobWithMime(base64String, mimeType);
        setFileData({ blob, mimeType });
        const reader = new FileReader();
        reader.readAsDataURL(blob);
        reader.onload = () => {
          setFileUrl(reader.result);
        };
        reader.onerror = () => {
          setFileErrMsg("Failed to load the file");
        };
      } else {
        // Non-PDF file (CSV, TXT, Excel, or non-convertible)
        // data is text, not base64
        setFileUrl("");
        setFileData({ blob: null, mimeType });
        const format = canFetchOriginal
          ? spreadsheetFormatOf(mimeType, selectedDoc?.document_name)
          : null;
        if (format) {
          fetchSpreadsheet(
            selectedDoc?.document_id,
            selectedDoc?.document_name,
            format,
          );
        } else {
          // Auto-switch to Raw View for non-PDF files
          setActiveKey("2");
        }
      }
    } else if (viewType === viewTypes.extract) {
      setExtractTxt(data?.data);
    }
  };

  // The original-file endpoint is on the private API only, and Simple Prompt
  // Studio has its own document API; both keep the Raw View fallback.
  const canFetchOriginal =
    !isPublicSource && !(isSimplePromptStudio && getDocumentsSps);

  const downloadSpreadsheet = (docId, docName, format) => {
    const cached = sheetDownloadRef.current;
    if (cached?.docId === docId && cached.format === format) {
      return cached.promise;
    }
    const download = {
      docId,
      format,
      promise: axiosPrivate({
        url: `/api/v1/unstract/${sessionDetails?.orgId}/prompt-studio/${details?.tool_id}/document/?document_id=${docId}`,
        method: "GET",
        responseType: "arraybuffer",
      }).then((res) => ({
        kind: "spreadsheet",
        data: res.data,
        format,
        name: docName,
      })),
    };
    // A failed download is not kept, so the next fetch tries again.
    download.promise.catch(() => {
      if (sheetDownloadRef.current === download) {
        sheetDownloadRef.current = null;
      }
    });
    sheetDownloadRef.current = download;
    return download.promise;
  };

  const fetchSpreadsheet = (docId, docName, format) => {
    if (sheetFile?.docId !== docId) {
      setIsSheetLoading(true);
    }
    downloadSpreadsheet(docId, docName, format)
      .then((source) => {
        if (selectedDocIdRef.current === docId) {
          setSheetFile({ docId, source });
        }
      })
      .catch(() => {
        if (selectedDocIdRef.current === docId) {
          setSheetFile(null);
          setFileErrMsg(
            "The spreadsheet couldn't be downloaded. The Raw View tab shows the extracted text.",
          );
        }
      })
      .finally(() => {
        if (selectedDocIdRef.current === docId) {
          setIsSheetLoading(false);
        }
      });
  };

  const handleGetDocsError = (err, viewType) => {
    if (viewType === viewTypes.original) {
      // The text preview can't read some spreadsheets (an ods, an xls
      // libmagic only calls a container); the original-file endpoint can,
      // so the name decides.
      const format = canFetchOriginal
        ? spreadsheetFormatOf(UNKNOWN_TYPE, selectedDoc?.document_name)
        : null;
      if (format) {
        setFileData({ blob: null, mimeType: UNKNOWN_TYPE });
        fetchSpreadsheet(
          selectedDoc?.document_id,
          selectedDoc?.document_name,
          format,
        );
        return;
      }
      setFileData({});
    }
    if (err?.response?.status === 404) {
      setErrorMessage(viewType);
    }
  };

  const handleLoadingStateUpdate = (viewType, value) => {
    if (viewType === viewTypes.original) {
      setIsDocLoading(value);
    }

    if (viewType === viewTypes.extract) {
      setIsExtractLoading(value);
    }
  };

  const handleActiveKeyChange = (key) => {
    setActiveKey(key);

    try {
      if (key === "2") {
        setPostHogCustomEvent("ps_raw_view_clicked", {
          info: "Clicked on the 'Raw View' tab",
        });
      }

      if (key === "3") {
        setPostHogCustomEvent("ps_summary_view_clicked", {
          info: "Clicked on the 'Summary View' tab",
        });
      }
    } catch (_err) {
      // If an error occurs while setting custom posthog event, ignore it and continue
    }
  };

  const setErrorMessage = (viewType) => {
    if (viewType === viewTypes.original) {
      setFileErrMsg("Document not found.");
    }

    if (viewType === viewTypes.extract) {
      setExtractErrMsg(
        "Raw content is not available. Please index or re-index to generate it.",
      );
    }
  };

  useEffect(() => {
    const index = [...listOfDocs].findIndex(
      (item) => item?.document_id === selectedDoc?.document_id,
    );
    setPage(index + 1);
  }, [selectedDoc, listOfDocs]);

  const handlePageLeft = () => {
    if (page <= 1) {
      return;
    }

    const newPage = page - 1;
    updatePageAndDoc(newPage);
  };

  const handlePageRight = () => {
    if (page >= listOfDocs?.length) {
      return;
    }

    const newPage = page + 1;
    updatePageAndDoc(newPage);
  };

  const updatePageAndDoc = (newPage) => {
    setPage(newPage);
    const newSelectedDoc = listOfDocs[newPage - 1];
    if (newSelectedDoc) {
      handleDocChange(newSelectedDoc);
    }
  };

  const sheetSource =
    sheetFile && sheetFile.docId === selectedDoc?.document_id
      ? sheetFile.source
      : null;

  // The first tab's label names what it shows.
  const isSpreadsheetDoc =
    canFetchOriginal &&
    spreadsheetFormatOf(fileData.mimeType ?? "", selectedDoc?.document_name) !==
      null;
  const originalViewLabel = isSpreadsheetDoc ? "Spreadsheet View" : "PDF View";
  const tabItems = items.map((item) => {
    if (item.key !== "1") {
      return item;
    }
    return {
      ...item,
      label: isSimplePromptStudio ? (
        <Tooltip title={originalViewLabel}>
          <FileText />
        </Tooltip>
      ) : (
        originalViewLabel
      ),
    };
  });

  const renderDoc = (docName, fileUrl, highlightData) => {
    if (sheetSource) {
      return (
        <div className="flex min-h-0 flex-1 flex-col">
          <SheetPreview key={sheetFile.docId} source={sheetSource} />
        </div>
      );
    }
    // Use mimeType from response for rendering decisions
    if (fileData.mimeType === "application/pdf") {
      return <PdfViewer fileUrl={fileUrl} highlightData={highlightData} />;
    }
    // Non-PDF: show placeholder message
    return (
      <div className="text-viewer-layout">
        <Typography.Text type="secondary">
          Document preview is not available for this file type. Please index the
          document and switch to Raw View.
        </Typography.Text>
      </div>
    );
  };

  return (
    <div className="doc-manager-layout">
      <div className="doc-manager-header">
        <div className="tools-main-tabs">
          <Tabs
            activeKey={activeKey}
            items={tabItems}
            onChange={handleActiveKeyChange}
            data-testid="doc-manager-tabs"
            moreIcon={<></>}
          />
        </div>
        {!isSimplePromptStudio && (
          <Space>
            {details?.enable_highlight && (
              <div>
                <Tag color="rgb(45, 183, 245)">
                  Confidence Score: {(() => {
                    const { confidence } = selectedHighlight || {};
                    // Handle new format: confidence is a number (average)
                    if (typeof confidence === "number") {
                      return confidence.toFixed(2);
                    }
                    // Handle word confidence format: object with line numbers as keys
                    if (
                      confidence &&
                      typeof confidence === "object" &&
                      !Array.isArray(confidence)
                    ) {
                      const values = Object.values(confidence);
                      if (
                        values.length > 0 &&
                        values.every((v) => typeof v === "number")
                      ) {
                        const avg =
                          values.reduce((sum, val) => sum + val, 0) /
                          values.length;
                        return avg.toFixed(2);
                      }
                    }
                    // Handle old format: nested array structure
                    if (confidence?.[0]?.[0]?.confidence) {
                      return confidence[0][0].confidence;
                    }
                    // Handle old format: empty array means confidence = 1
                    if (
                      Array.isArray(confidence?.[0]) &&
                      confidence[0].length === 0
                    ) {
                      return "1";
                    }
                    return "NA";
                  })()}
                </Tag>
              </div>
            )}
            <div className="doc-main-title-div">
              {selectedDoc ? (
                <Tooltip title={selectedDoc?.document_name}>
                  <Typography.Text className="doc-main-title" ellipsis>
                    {selectedDoc?.document_name}
                  </Typography.Text>
                </Tooltip>
              ) : null}
            </div>
            <div>
              <Tooltip title="Manage Document Variants">
                <Button
                  className="doc-manager-btn"
                  onClick={() => setOpenManageDocsModal(true)}
                >
                  <Typography.Text ellipsis>Manage Documents</Typography.Text>
                </Button>
              </Tooltip>
            </div>
            <div>
              <Button
                type="text"
                size="small"
                disabled={
                  !selectedDoc ||
                  isMultiPassExtractLoading ||
                  isSinglePassExtractLoading ||
                  page <= 1
                }
                data-testid="doc-manager-prev-doc-btn"
                onClick={handlePageLeft}
              >
                <ChevronLeft className="doc-manager-paginate-icon" />
              </Button>
              <Button
                type="text"
                size="small"
                disabled={
                  !selectedDoc ||
                  isMultiPassExtractLoading ||
                  isSinglePassExtractLoading ||
                  page >= listOfDocs?.length
                }
                data-testid="doc-manager-next-doc-btn"
                onClick={handlePageRight}
              >
                <ChevronRight className="doc-manager-paginate-icon" />
              </Button>
            </div>
          </Space>
        )}
      </div>
      {activeKey === "1" && (
        <DocumentViewer
          doc={selectedDoc?.document_name}
          isLoading={isDocLoading || isSheetLoading}
          isContentAvailable={
            fileUrl?.length > 0 ||
            sheetSource !== null ||
            (!fileErrMsg &&
              fileData.mimeType &&
              fileData.mimeType !== "application/pdf")
          }
          setOpenManageDocsModal={setOpenManageDocsModal}
          errMsg={fileErrMsg}
        >
          {renderDoc(selectedDoc?.document_name, blobFileUrl, highlightData)}
        </DocumentViewer>
      )}
      {activeKey === "2" && (
        <DocumentViewer
          doc={selectedDoc?.document_name}
          isLoading={isExtractLoading}
          isContentAvailable={extractTxt?.length > 0}
          setOpenManageDocsModal={setOpenManageDocsModal}
          errMsg={extractErrMsg}
        >
          <TextViewerPre text={extractTxt} />
        </DocumentViewer>
      )}
      {SummarizeView && !isSimplePromptStudio && activeKey === "3" && (
        <SummarizeView
          setOpenManageDocsModal={setOpenManageDocsModal}
          currDocIndexStatus={currDocIndexStatus}
        />
      )}
      <ManageDocsModal
        open={openManageDocsModal}
        setOpen={setOpenManageDocsModal}
        generateIndex={generateIndex}
        handleUpdateTool={handleUpdateTool}
        handleDocChange={handleDocChange}
      />
    </div>
  );
}

DocumentManager.propTypes = {
  generateIndex: PropTypes.func.isRequired,
  handleUpdateTool: PropTypes.func.isRequired,
  handleDocChange: PropTypes.func.isRequired,
};

export { DocumentManager };
