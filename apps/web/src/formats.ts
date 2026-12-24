import type { EdiFormat } from "./api";

export const FORMAT_LABELS: Record<EdiFormat, string> = {
  edifact: "EDIFACT INVOIC",
  x12: "X12 810",
  ubl: "UBL Invoice (EN 16931)",
  "ubl-tr": "UBL-TR (e-Fatura)",
  cii: "CII (raw XML)",
  zugferd: "ZUGFeRD / Factur-X (PDF)",
};

export const FORMAT_OPTIONS = Object.entries(FORMAT_LABELS).map(([value, label]) => ({ value, label }));

export const FORMAT_FILE_INFO: Record<EdiFormat, { ext: string; mimeType: string }> = {
  edifact: { ext: "edi", mimeType: "application/edifact" },
  x12: { ext: "x12", mimeType: "application/edi-x12" },
  ubl: { ext: "xml", mimeType: "application/xml" },
  "ubl-tr": { ext: "xml", mimeType: "application/xml" },
  cii: { ext: "xml", mimeType: "application/xml" },
  zugferd: { ext: "pdf", mimeType: "application/pdf" },
};

export function downloadBlob(filename: string, data: BlobPart, mimeType: string) {
  const url = URL.createObjectURL(new Blob([data], { type: mimeType }));
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

export function downloadInvoice(basename: string, format: EdiFormat, content: string, encoding?: "base64") {
  const { ext, mimeType } = FORMAT_FILE_INFO[format];
  const data = encoding === "base64" ? Uint8Array.from(atob(content), (c) => c.charCodeAt(0)) : content;
  downloadBlob(`${basename}.${ext}`, data, mimeType);
}
