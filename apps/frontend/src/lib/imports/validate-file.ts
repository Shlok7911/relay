import { MAX_UPLOAD_BYTES } from "@/lib/api/limits";

const MACRO_SUFFIXES = new Set([".xls", ".xlsm"]);
const ALLOWED_SUFFIXES = new Set([".csv", ".xlsx"]);

/**
 * Mirror `inspect_filename` and the empty/oversize checks in `accept_upload`.
 * The backend response remains the authority if a file gets past this check.
 */
export function validateUploadFile(file: File): string | null {
  const name = file.name;
  if (typeof name !== "string" || !name.trim()) return "A file name is required.";
  if (name !== name.trim() || name.length > 255) {
    return "The file name is empty or longer than 255 characters.";
  }
  if ([...name].some((char) => char.charCodeAt(0) < 32) || name.includes("/") || name.includes("\\")) {
    return "The file name contains a path or control character.";
  }
  const suffixes = pythonSuffixes(name);
  if (suffixes.length > 1) return "Files with more than one extension are not accepted.";
  if (suffixes.length !== 1) return "Only .csv and .xlsx files are accepted.";
  const suffix = suffixes[0];
  if (MACRO_SUFFIXES.has(suffix)) return "Macro and legacy Excel workbooks are not accepted.";
  if (!ALLOWED_SUFFIXES.has(suffix)) return "Only .csv and .xlsx files are accepted.";
  if (!pythonStem(name).trim()) return "A file name is required.";
  if (file.size === 0) return "The file is empty.";
  if (file.size > MAX_UPLOAD_BYTES) return "The file is larger than the upload limit.";
  return null;
}

function pythonSuffixes(filename: string): string[] {
  const name = filename.split(/[/\\]/).pop() ?? "";
  const parts = name.split(".");
  if (parts.length < 2) return [];
  return parts.slice(1).map((part) => `.${part.toLowerCase()}`);
}

function pythonStem(filename: string): string {
  const name = filename.split(/[/\\]/).pop() ?? "";
  const suffixes = pythonSuffixes(filename);
  if (suffixes.length === 0) return name;
  const last = suffixes[suffixes.length - 1];
  return name.slice(0, Math.max(0, name.length - last.length));
}
