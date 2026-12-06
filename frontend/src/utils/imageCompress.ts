/**
 * Lightweight client-side photo compression for mobile camera captures.
 * Shrinks 12–48 MP phone photos to crisp ~1800px JPEGs (~200–400 KB) so multi-page
 * paper contract audits upload rapidly over cellular networks within the 10 MB limit.
 */

const IMAGE_EXTENSIONS = [".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"];

export function isPdfFile(file: File): boolean {
  const name = file.name.toLowerCase();
  return name.endsWith(".pdf") || file.type === "application/pdf";
}

export function isDocxFile(file: File): boolean {
  const name = file.name.toLowerCase();
  return (
    name.endsWith(".docx") ||
    file.type ===
      "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
  );
}

export function isImageFile(file: File): boolean {
  const name = file.name.toLowerCase();
  if (file.type && file.type.startsWith("image/")) {
    return !file.type.includes("svg") && !file.type.includes("gif");
  }
  return IMAGE_EXTENSIONS.some((ext) => name.endsWith(ext));
}

function loadImageElement(file: File): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      resolve(img);
    };
    img.onerror = (err) => {
      URL.revokeObjectURL(url);
      reject(err);
    };
    img.src = url;
  });
}

export async function compressPhotoFile(
  file: File,
  maxDimension = 1800,
  quality = 0.85
): Promise<File> {
  if (!isImageFile(file)) return file;
  // Already small JPEG/PNG — skip unnecessary re-encode unless dimensions are huge
  try {
    const img = await loadImageElement(file);
    const width = img.naturalWidth || img.width;
    const height = img.naturalHeight || img.height;
    if (!width || !height) return file;

    const longest = Math.max(width, height);
    if (longest <= maxDimension && file.size <= 450 * 1024 && file.type === "image/jpeg") {
      return file;
    }

    const scale = longest > maxDimension ? maxDimension / longest : 1;
    const targetW = Math.max(1, Math.round(width * scale));
    const targetH = Math.max(1, Math.round(height * scale));

    const canvas = document.createElement("canvas");
    canvas.width = targetW;
    canvas.height = targetH;
    const ctx = canvas.getContext("2d");
    if (!ctx) return file;

    // White background so transparent PNGs compress cleanly to JPEG
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, targetW, targetH);
    ctx.drawImage(img, 0, 0, targetW, targetH);

    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, "image/jpeg", quality)
    );
    if (!blob) return file;

    // Only replace if compressed result is actually smaller (or needed resizing)
    if (scale === 1 && blob.size >= file.size) {
      return file;
    }

    const baseName = file.name.replace(/\.[^.]+$/, "") || "photo";
    return new File([blob], `${baseName}.jpg`, {
      type: "image/jpeg",
      lastModified: Date.now(),
    });
  } catch {
    // Fallback gracefully to raw file if browser canvas cannot decode format
    return file;
  }
}
