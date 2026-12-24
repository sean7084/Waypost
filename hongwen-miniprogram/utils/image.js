// Photo / video capture helper: one chooseMedia picker for both media types.
//
// Port of miniprogram/utils/image.js. Compression runs at capture time so the
// upload stays under the backend's 15MB chat cap with room to spare, and so a
// 12MP phone original never leaves the device.
//
// Pipeline per photo:
//   1. chooseMedia with sizeType:['compressed'] (cheap first pass)
//   2. getImageInfo -> compute scale to cap the long edge
//   3. compressImage with quality + scaled dimensions (deterministic cap)
//   4. saveFile so the path survives until the upload completes
// Each step falls back to the previous path on failure, so capture never breaks
// (PNG/HEIC that compressImage won't touch still gets resized or passed through).
// A video is passed through as picked (WeChat compresses the clip on pick, 60s
// cap); the backend stores it for a later moderation pass.
const MAX_LONG_EDGE = 1920; // px - full-HD reviewable, ~300 KB at q80 for 12 MP JPEG
const QUALITY = 80; // JPEG only; ignored for PNG

function chooseMedia(opts) {
  return new Promise((resolve, reject) => {
    wx.chooseMedia({ ...opts, success: resolve, fail: reject });
  });
}

function getImageInfo(src) {
  return new Promise((resolve, reject) => {
    wx.getImageInfo({ src, success: resolve, fail: reject });
  });
}

function compressImage(opts) {
  return new Promise((resolve, reject) => {
    wx.compressImage({ ...opts, success: resolve, fail: reject });
  });
}

function saveFile(tempFilePath) {
  return new Promise((resolve) => {
    wx.getFileSystemManager().saveFile({
      tempFilePath,
      success: (s) => resolve(s.savedFilePath),
      fail: () => resolve(tempFilePath),
    });
  });
}

async function compressAndSave(tempFilePath) {
  let src = tempFilePath;
  try {
    const info = await getImageInfo(src);
    const scale = Math.min(1, MAX_LONG_EDGE / Math.max(info.width, info.height));
    const res = await compressImage({
      src,
      quality: QUALITY,
      compressedWidth: Math.round(info.width * scale),
      compressedHeight: Math.round(info.height * scale),
    });
    src = res.tempFilePath;
  } catch (_e) {
    // PNG / HEIC / getImageInfo failure: keep the sizeType-compressed temp path.
  }
  return saveFile(src);
}

// Pick one photo or video (camera or album picker decides what it offers).
// Resolves { mediaType, filePath, previewPath } and rejects on cancel.
// Videos pass through with the WeChat thumb; photos are compressed later by
// the caller (chat.js) so the "attached" hint can show before compression.
// Keep pages/components on this helper, never on wx.chooseMedia.
async function pickMedia({ sourceType = ['album', 'camera'] } = {}) {
  const res = await chooseMedia({
    count: 1,
    mediaType: ['image', 'video'],
    sourceType,
    sizeType: ['compressed'],
    maxDuration: 60,
    camera: 'back',
  });
  const file = (res.tempFiles || [])[0] || {};
  if (!file.tempFilePath) throw new Error('chooseMedia returned no file');
  const isVideo = file.fileType === 'video' || /\.(mp4|mov|m4v|3gp)$/i.test(file.tempFilePath);
  if (isVideo) {
    return { mediaType: 'video', filePath: file.tempFilePath, previewPath: file.thumbTempFilePath || '' };
  }
  return { mediaType: 'image', filePath: file.tempFilePath, previewPath: file.tempFilePath };
}

module.exports = { pickMedia, compressAndSave, MAX_LONG_EDGE, QUALITY };