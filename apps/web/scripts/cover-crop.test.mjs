import test from 'node:test';
import assert from 'node:assert/strict';
import {fitCrop, moveCrop, resizeCrop, setCropDimension, encodeCoverCrop} from '../public/review-native/cover-crop.js';

const near = (actual, expected) => assert.ok(Math.abs(actual - expected) < 1e-7, `${actual} != ${expected}`);
function within(image, box) {
  assert.ok(box.width > 0 && box.height > 0);
  assert.ok(box.x >= -1e-7 && box.y >= -1e-7);
  assert.ok(box.x + box.width <= image.width + 1e-7);
  assert.ok(box.y + box.height <= image.height + 1e-7);
}

test('portrait source fills a landscape crop without letterboxing or stretching', () => {
  const image = {width:900, height:1600};
  const box = fitCrop(image, 16/9);
  near(box.width, 900); near(box.height, 506.25); near(box.y, 546.875);
  assert.equal(moveCrop(image, box, 5000, -5000).y, 0);
  const bottom = moveCrop(image, box, -5000, 5000);
  near(bottom.y + bottom.height, image.height); near(bottom.x, 0);
});

test('locked resize fixes the opposite corner for each handle and clamps any drag to the source', () => {
  for (const image of [{width:1920,height:1080}, {width:720,height:1280}, {width:1,height:12}]) {
    for (const ratio of [16/9, 1, 9/16, 4/3, image.width / image.height]) {
      const initial = fitCrop(image, ratio, 2);
      for (const corner of ['nw','ne','sw','se']) {
        for (const [dx,dy] of [[0,0],[100,-50],[-100,-75],[1e6,-1e6],[1e6,1e6],[-1e6,-1e6]]) {
          const next = resizeCrop(image, initial, corner, dx, dy, ratio);
          within(image, next); near(next.width / next.height, ratio);
          if (corner.endsWith('e')) near(next.x, initial.x);
          else near(next.x + next.width, initial.x + initial.width);
          if (corner.startsWith('s')) near(next.y, initial.y);
          else near(next.y + next.height, initial.y + initial.height);
        }
      }
    }
  }
});

test('free crop can change width or height independently; resizing and zoom preserve the requested framing', () => {
  const image = {width:1600,height:900};
  const initial = fitCrop(image, 1, 2);
  const wide = resizeCrop(image, initial, 'se', 100, 0);
  near(wide.width - initial.width, 100); near(wide.height, initial.height);
  const narrow = setCropDimension(image, wide, 'width', 320);
  near(narrow.width, 320); near(narrow.height, wide.height);
  const pixel = setCropDimension(image, setCropDimension(image, wide, 'width', 1), 'height', 1);
  near(pixel.width, 1); near(pixel.height, 1); within(image,pixel);
  const tinyLocked = setCropDimension(image, fitCrop(image,16/9), 'width', 16, 16/9);
  near(tinyLocked.width, 16); near(tinyLocked.height, 9); within(image,tinyLocked);
  near(narrow.x + narrow.width / 2, wide.x + wide.width / 2);
  const locked = setCropDimension(image, initial, 'height', 150, 1);
  near(locked.width, 150); near(locked.height, 150);
  const max = setCropDimension(image, initial, 'height', 1200, 1);
  near(max.width, 900); within(image,max);
  const hitEdge = fitCrop(image, 1, 1, {x:0,y:0});
  near(hitEdge.x,0); near(hitEdge.y,0);
});

test('JPEG encoder draws only the chosen source rectangle and reduces resolution to respect the byte budget', async () => {
  const calls = [];
  const image = {};
  const canvas = {
    getContext() { return {fillRect(){}, drawImage(...args){ calls.push(args); }}; },
    toBlob(callback, type) {
      callback(new Blob([new Uint8Array(this.width * this.height / 4)], {type}));
    },
  };
  const oldDocument = globalThis.document, oldReader = globalThis.FileReader;
  try {
    globalThis.document = {createElement(){ return canvas; }};
    globalThis.FileReader = class {
      readAsDataURL(blob) {
        this.result = 'data:image/jpeg;base64,' + Buffer.alloc(blob.size).toString('base64');
        this.onload();
      }
    };
    const result = await encodeCoverCrop(image, {x:222,y:57,width:800,height:450},
      {maxDimension:640,maxDataUrlLength:20000});
    assert.match(result, /^data:image\/jpeg;base64,/);
    assert.ok(result.length <= 20000);
    for (const call of calls) {
      assert.deepEqual(call.slice(0,7), [image,222,57,800,450,0,0]);
      assert.ok(Math.abs(call[7] / call[8] - 16/9) < 0.02);
    }
    assert.equal(calls[0][7], 640);
    assert.ok(calls.at(-1)[7] < 640);
  } finally {
    if (oldDocument === undefined) delete globalThis.document; else globalThis.document = oldDocument;
    if (oldReader === undefined) delete globalThis.FileReader; else globalThis.FileReader = oldReader;
  }
});
