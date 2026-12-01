// 圖片的進出格式。事件紀錄只記檔名，圖片本身存在 session 的 images/ 資料夾，避免 events.jsonl 變得很大。

export type ImageInput = { mediaType: string; data: string };

export type ImageRef = { file: string; mediaType: string };

export const MAX_IMAGES_PER_MESSAGE = 8;
export const MAX_IMAGE_BYTES = 5 * 1024 * 1024;
// 估算上下文大小時每張圖片算多少 token。只用來決定要不要壓縮，不是精確值。
export const IMAGE_TOKEN_ESTIMATE = 1_000;

const EXTENSION_BY_MEDIA_TYPE: Record<string, string> = {
  'image/png': 'png',
  'image/jpeg': 'jpg',
  'image/gif': 'gif',
  'image/webp': 'webp',
};
const BASE64_PATTERN = /^[A-Za-z0-9+/]*={0,2}$/;
const BASE64_CHARS_PER_3_BYTES = 4;

export function extensionFor(mediaType: string): string | null {
  return EXTENSION_BY_MEDIA_TYPE[mediaType] ?? null;
}

export function mediaTypeForFile(file: string): string | null {
  const extension = file.slice(file.lastIndexOf('.') + 1).toLowerCase();
  const found = Object.entries(EXTENSION_BY_MEDIA_TYPE).find(([, ext]) => ext === extension);
  return found ? found[0] : null;
}

/** 檢查外部送進來的圖片清單。回傳字串代表不合格的原因。 */
export function parseImageInputs(value: unknown): ImageInput[] | string {
  if (value === undefined || value === null) return [];
  if (!Array.isArray(value)) return 'images 必須是陣列';
  if (value.length > MAX_IMAGES_PER_MESSAGE) return `一則訊息最多 ${MAX_IMAGES_PER_MESSAGE} 張圖片`;
  const images: ImageInput[] = [];
  for (const [index, item] of value.entries()) {
    const mediaType = (item as ImageInput | null)?.mediaType;
    const data = (item as ImageInput | null)?.data;
    if (typeof mediaType !== 'string' || !extensionFor(mediaType)) {
      return `第 ${index + 1} 張圖片的 mediaType 不支援，可用：${Object.keys(EXTENSION_BY_MEDIA_TYPE).join('、')}`;
    }
    if (typeof data !== 'string' || data.length === 0 || !BASE64_PATTERN.test(data)) {
      return `第 ${index + 1} 張圖片的 data 必須是 base64 字串（不含 data: 開頭）`;
    }
    if ((data.length / BASE64_CHARS_PER_3_BYTES) * 3 > MAX_IMAGE_BYTES) {
      return `第 ${index + 1} 張圖片超過 ${MAX_IMAGE_BYTES / 1024 / 1024} MB`;
    }
    images.push({ mediaType, data });
  }
  return images;
}

const IMAGE_OUTPUT = Symbol('imageOutput');

export type ImageOutput = { [IMAGE_OUTPUT]: true; text: string; images: ImageInput[] };

/** 工具要把圖片交給模型時，回傳這個函式的結果。只回傳文字的工具不需要用。 */
export function withImages(text: string, images: ImageInput[]): ImageOutput {
  return { [IMAGE_OUTPUT]: true, text, images };
}

export function isImageOutput(value: unknown): value is ImageOutput {
  return typeof value === 'object' && value !== null && (value as ImageOutput)[IMAGE_OUTPUT] === true;
}
