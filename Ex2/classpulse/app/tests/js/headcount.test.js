// Optional front-end tests for public/headcount.js (the only logic that runs in the browser).
// They need Node.js:  node --test tests/js
const test = require('node:test');
const assert = require('node:assert');
const { tileGrid, mergeBoxes } = require('../../public/headcount');

test('head count: the photo is cut into overlapping tiles that cover it completely', () => {
  assert.deepStrictEqual(tileGrid(300, 200), [{ x: 0, y: 0, w: 300, h: 200 }]); // small photo: no tiling
  const tiles = tileGrid(2560, 1920);
  assert.deepStrictEqual(tiles[0], { x: 0, y: 0, w: 2560, h: 1920 }); // whole photo first
  const grid = tiles.slice(1);
  assert.strictEqual(grid.length, 6 * 4);
  assert.ok(grid.every((t) => t.x >= 0 && t.y >= 0 && t.x + t.w <= 2561 && t.y + t.h <= 1921));
  assert.ok(Math.max(...grid.map((t) => t.x + t.w)) >= 2559 && Math.max(...grid.map((t) => t.y + t.h)) >= 1919);
  assert.ok(grid[1].x < grid[0].x + grid[0].w); // neighbours overlap
  // every pixel on a coarse lattice is inside at least one tile
  for (let x = 0; x < 2560; x += 40) for (let y = 0; y < 1920; y += 40) {
    assert.ok(grid.some((t) => x >= t.x && x < t.x + t.w && y >= t.y && y < t.y + t.h), `uncovered ${x},${y}`);
  }
});

test('head count: boxes of the same person are merged, different people are kept', () => {
  const person = { x: 100, y: 100, w: 60, h: 120, score: 0.9 };
  const sameShifted = { x: 104, y: 98, w: 60, h: 120, score: 0.6 }; // seen again in the next tile
  const cutByTileBorder = { x: 100, y: 100, w: 30, h: 120, score: 0.5 }; // half of the same person
  const torsoOnly = { x: 110, y: 110, w: 40, h: 50, score: 0.4 };
  const neighbour = { x: 170, y: 100, w: 60, h: 120, score: 0.8 }; // sits next to them
  const behind = { x: 130, y: 60, w: 60, h: 120, score: 0.7 }; // partly hidden, overlaps a little
  const kept = mergeBoxes([sameShifted, torsoOnly, neighbour, person, cutByTileBorder, behind]);
  assert.deepStrictEqual(kept.map((b) => b.score), [0.9, 0.8, 0.7]);
  assert.deepStrictEqual(mergeBoxes([]), []);
});
