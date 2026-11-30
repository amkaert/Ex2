// Head count from a class photo.
//
// Problem: the detector (COCO-SSD) shrinks every input to about 300 pixels, so in a photo of a whole
// lecture hall the students in the back rows become a few pixels and are missed.
// Solution: cut the photo into overlapping tiles, run the detector on each tile (so every person is
// seen several times larger), then merge the boxes that describe the same person.
//
// The geometry below is pure (no browser needed), so it is unit-tested in Node.
(function (root) {
  const MAX_SIDE = 2560; // larger photos are scaled down first
  const TILE = 400; // target tile size in pixels
  const OVERLAP = 0.25; // neighbouring tiles share 25%, so a person on a border is whole in one of them

  /** The full image first (finds the big people in front), then a grid of overlapping tiles. */
  function tileGrid(width, height) {
    const tiles = [{ x: 0, y: 0, w: width, h: height }];
    const cols = Math.min(6, Math.max(1, Math.round(width / TILE)));
    const rows = Math.min(4, Math.max(1, Math.round(height / TILE)));
    if (cols * rows === 1) return tiles;
    const tw = width / (1 + (cols - 1) * (1 - OVERLAP));
    const th = height / (1 + (rows - 1) * (1 - OVERLAP));
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        tiles.push({ x: Math.round(c * tw * (1 - OVERLAP)), y: Math.round(r * th * (1 - OVERLAP)), w: Math.round(tw), h: Math.round(th) });
      }
    }
    return tiles;
  }

  function overlap(a, b) {
    const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
    const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
    if (w <= 0 || h <= 0) return { iou: 0, contained: 0 };
    const inter = w * h;
    return { iou: inter / (a.w * a.h + b.w * b.h - inter), contained: inter / Math.min(a.w * a.h, b.w * b.h) };
  }

  /**
   * Keeps one box per person. Two boxes are the same person when they overlap a lot (IoU), or when
   * one lies mostly inside the other (a person cut by a tile border, or a torso inside a whole body).
   */
  function mergeBoxes(boxes) {
    const kept = [];
    for (const box of boxes.slice().sort((a, b) => b.score - a.score)) {
      const same = kept.some((k) => {
        const o = overlap(k, box);
        return o.iou > 0.45 || o.contained > 0.7;
      });
      if (!same) kept.push(box);
    }
    return kept;
  }

  /**
   * @param {HTMLImageElement} img
   * @param {{detect: Function}} detector  a loaded COCO-SSD model
   * @param {(fraction: number) => void} onProgress
   * @returns {Promise<{boxes: object[], canvas: HTMLCanvasElement}>} canvas = the photo with the boxes drawn
   */
  async function countPeople(img, detector, onProgress = () => {}) {
    const scale = Math.min(1, MAX_SIDE / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    const ctx = canvas.getContext('2d');
    ctx.drawImage(img, 0, 0, canvas.width, canvas.height);

    const tiles = tileGrid(canvas.width, canvas.height);
    const piece = document.createElement('canvas');
    const found = [];
    for (let i = 0; i < tiles.length; i++) {
      const t = tiles[i];
      piece.width = t.w;
      piece.height = t.h;
      piece.getContext('2d').drawImage(canvas, t.x, t.y, t.w, t.h, 0, 0, t.w, t.h);
      const predictions = await detector.detect(piece, 60, 0.3);
      for (const p of predictions) {
        if (p.class !== 'person') continue;
        const [x, y, w, h] = p.bbox;
        if (i > 0 && w * h > 0.9 * t.w * t.h) continue; // "the whole tile is a person" is nearly always a false alarm
        found.push({ x: x + t.x, y: y + t.y, w, h, score: p.score });
      }
      onProgress((i + 1) / tiles.length);
      await new Promise((r) => setTimeout(r)); // let the page repaint between tiles
    }

    const boxes = mergeBoxes(found);
    ctx.lineWidth = Math.max(2, canvas.width / 500);
    ctx.strokeStyle = '#ff5c7a';
    for (const b of boxes) ctx.strokeRect(b.x, b.y, b.w, b.h);
    return { boxes, canvas };
  }

  /** A small JPEG of the photo, for the optional "count with AI" request. */
  function toJpegDataUrl(img, maxSide = 1600) {
    const scale = Math.min(1, maxSide / Math.max(img.naturalWidth, img.naturalHeight));
    const canvas = document.createElement('canvas');
    canvas.width = Math.round(img.naturalWidth * scale);
    canvas.height = Math.round(img.naturalHeight * scale);
    canvas.getContext('2d').drawImage(img, 0, 0, canvas.width, canvas.height);
    return canvas.toDataURL('image/jpeg', 0.85);
  }

  const api = { tileGrid, mergeBoxes, countPeople, toJpegDataUrl };
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
  else root.HeadCount = api;
})(typeof window !== 'undefined' ? window : globalThis);
