import { MAX_UPLOAD_BYTES } from "@/lib/api/limits";

const ALLOWED = new Set([".pdf", ".docx", ".txt", ".md", ".markdown"]);
const SPREADSHEETS = new Set([".csv", ".xlsx", ".xls", ".xlsm"]);

/** Client-side mirror of the knowledge upload check. The backend remains the authority. */
export function validateKnowledgeFile(file: File): string | null {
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
  if (suffixes.length !== 1) return "Only PDF, Word, plain text, and Markdown files are accepted.";
  const suffix = suffixes[0];
  if (SPREADSHEETS.has(suffix)) {
    return "Spreadsheets are not part of the knowledge library. Upload a PDF, Word, text, or Markdown file.";
  }
  if (!ALLOWED.has(suffix)) return "Only PDF, Word, plain text, and Markdown files are accepted.";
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
