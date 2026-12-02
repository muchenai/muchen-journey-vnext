const CORNERS = ['nw', 'ne', 'sw', 'se'];
const RATIOS = new Map([['16:9', 16/9], ['4:3', 4/3], ['1:1', 1], ['9:16', 9/16]]);
const clamp = (value, min, max) => Math.max(min, Math.min(max, value));

// All edit coordinates are in source pixels. A resize of the dialog only changes its projection.
export function fitCrop(image, ratio, zoom = 1, center = {x:image.width / 2, y:image.height / 2}) {
  const fullWidth = Math.min(image.width, image.height * ratio);
  const maxZoom = Math.max(1, Math.min(fullWidth, fullWidth / ratio));
  const width = fullWidth / clamp(zoom, 1, maxZoom);
  const height = Math.min(image.height, width / ratio);
  return {
    x: clamp(center.x - width / 2, 0, image.width - width),
    y: clamp(center.y - height / 2, 0, image.height - height),
    width, height,
  };
}

export function moveCrop(image, box, dx, dy) {
  return {...box, x:clamp(box.x + dx, 0, image.width - box.width),
    y:clamp(box.y + dy, 0, image.height - box.height)};
}

export function resizeCrop(image, box, corner, dx, dy, ratio) {
  const sx = corner.endsWith('e') ? 1 : -1, sy = corner.startsWith('s') ? 1 : -1;
  const anchorX = sx > 0 ? box.x : box.x + box.width;
  const anchorY = sy > 0 ? box.y : box.y + box.height;
  const availableWidth = sx > 0 ? image.width - anchorX : anchorX;
  const availableHeight = sy > 0 ? image.height - anchorY : anchorY;
  let width, height;
  if (ratio) {
    // Project the drag onto the locked diagonal. Horizontal and vertical drags both work.
    const along = (dx * sx * ratio + dy * sy) / (ratio * ratio + 1);
    const largest = Math.min(availableWidth, availableHeight * ratio);
    const smallest = Math.min(largest, Math.max(1, ratio));
    width = clamp(box.width + along * ratio, smallest, largest);
    height = width / ratio;
  } else {
    width = clamp(box.width + sx * dx, Math.min(1, availableWidth), availableWidth);
    height = clamp(box.height + sy * dy, Math.min(1, availableHeight), availableHeight);
  }
  return {x:sx > 0 ? anchorX : anchorX - width, y:sy > 0 ? anchorY : anchorY - height, width, height};
}

function centerOf(box) {
  return {x:box.x + box.width / 2, y:box.y + box.height / 2};
}

function cropZoom(image, box) {
  return Math.min(image.width / box.width, image.height / box.height);
}

export function setCropDimension(image, box, axis, value, ratio) {
  const center = centerOf(box);
  if (ratio) {
    const full = fitCrop(image, ratio);
    return fitCrop(image, ratio, full[axis] / Math.max(1, value), center);
  }
  const size = clamp(value, 1, image[axis]);
  const result = {...box, [axis]:size};
  return moveCrop(image, result, center.x - result.width / 2 - result.x, center.y - result.height / 2 - result.y);
}

function cornerPoint(box, corner) {
  return {x:box.x + (corner.endsWith('e') ? box.width : 0),
    y:box.y + (corner.startsWith('s') ? box.height : 0)};
}

function hitTest(point, box, radius) {
  let nearest = null, distance = radius;
  for (const corner of CORNERS) {
    const p = cornerPoint(box, corner);
    const d = Math.hypot(p.x - point.x, p.y - point.y);
    if (d < distance) { nearest = corner; distance = d; }
  }
  if (nearest) return nearest;
  return point.x >= box.x && point.x <= box.x + box.width && point.y >= box.y && point.y <= box.y + box.height ? 'move' : '';
}

function paintStage(canvas, image, box) {
  const width = canvas.clientWidth, height = canvas.clientHeight;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  if (!width || !height) return null;
  const w = Math.round(width * dpr), h = Math.round(height * dpr);
  if (canvas.width !== w) canvas.width = w;
  if (canvas.height !== h) canvas.height = h;
  const ctx = canvas.getContext('2d');
  ctx.setTransform(w / width, 0, 0, h / height, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const scale = Math.min((width - 18) / image.naturalWidth, (height - 18) / image.naturalHeight);
  const iw = image.naturalWidth * scale, ih = image.naturalHeight * scale;
  const x = (width - iw) / 2, y = (height - ih) / 2;
  ctx.drawImage(image, x, y, iw, ih);
  const selected = {x:x + box.x * scale, y:y + box.y * scale, width:box.width * scale, height:box.height * scale};
  ctx.fillStyle = 'rgba(6, 12, 22, 0.62)';
  ctx.beginPath();
  ctx.rect(x, y, iw, ih);
  ctx.rect(selected.x, selected.y, selected.width, selected.height);
  ctx.fill('evenodd');
  ctx.beginPath();
  for (const fraction of [1/3, 2/3]) {
    const col = selected.x + fraction * selected.width, row = selected.y + fraction * selected.height;
    ctx.moveTo(col, selected.y); ctx.lineTo(col, selected.y + selected.height);
    ctx.moveTo(selected.x, row); ctx.lineTo(selected.x + selected.width, row);
  }
  ctx.strokeStyle = 'rgba(255,255,255,0.5)'; ctx.lineWidth = 1; ctx.stroke();
  ctx.strokeStyle = 'white'; ctx.lineWidth = 2;
  ctx.strokeRect(selected.x, selected.y, selected.width, selected.height);
  for (const corner of CORNERS) {
    const p = cornerPoint(selected, corner);
    ctx.beginPath(); ctx.arc(p.x, p.y, 5.5, 0, Math.PI * 2);
    ctx.fillStyle = 'white'; ctx.fill(); ctx.strokeStyle = '#175dc0'; ctx.stroke();
  }
  return {scale, x, y, selected};
}

export async function encodeCoverCrop(image, box, {maxDimension = 1280, maxDataUrlLength = 128000} = {}) {
  const canvas = document.createElement('canvas');
  let scale = Math.min(1, maxDimension / Math.max(box.width, box.height));
  while (scale > 0) {
    canvas.width = Math.max(1, Math.round(box.width * scale));
    canvas.height = Math.max(1, Math.round(box.height * scale));
    const ctx = canvas.getContext('2d', {alpha:false});
    ctx.fillStyle = 'white'; ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(image, box.x, box.y, box.width, box.height, 0, 0, canvas.width, canvas.height);
    for (const quality of [0.88, 0.72, 0.54]) {
      const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));
      if (!blob || blob.type !== 'image/jpeg') throw new Error('浏览器未能生成 JPEG 封面。');
      if (23 + Math.ceil(blob.size / 3) * 4 <= maxDataUrlLength) {
        return new Promise((resolve, reject) => {
          const reader = new FileReader();
          reader.onload = () => resolve(reader.result);
          reader.onerror = () => reject(new Error('裁剪后的封面读取失败。'));
          reader.readAsDataURL(blob);
        });
      }
    }
    if (canvas.width === 1 && canvas.height === 1) break;
    scale *= 0.72;
  }
  throw new Error('裁剪后的封面超过大小限制。');
}

/** Resolve to a cropped JPEG data URL, or null when the user cancels. */
export function cropCoverImage(source, options = {}) {
  const dialog = document.createElement('dialog');
  dialog.className = 'journey-crop-dialog';
  dialog.setAttribute('aria-label', '裁剪封面');
  dialog.innerHTML = `<h2>裁剪封面</h2>
    <p class="crop-help">拖动选框移动位置，拖动四角调整范围。也可用方向键微调位置。</p>
    <canvas data-crop-stage tabindex="0" aria-label="封面裁剪画布，方向键移动选区">封面裁剪预览</canvas>
    <fieldset class="crop-controls" disabled>
      <label>长宽比例<select data-crop-ratio><option value="16:9">横屏 16:9</option>
        <option value="4:3">横屏 4:3</option><option value="1:1">正方形 1:1</option>
        <option value="9:16">竖屏 9:16</option><option value="original">原图比例</option><option value="free">自由比例</option></select></label>
      <label>选区宽度（像素）<input type="number" data-crop-width min="1" step="1" inputmode="numeric"></label>
      <label>选区高度（像素）<input type="number" data-crop-height min="1" step="1" inputmode="numeric"></label>
      <label class="crop-zoom">取景缩放 <output data-zoom-value></output>
        <input type="range" data-crop-zoom min="1" max="8" step="0.01" value="1"></label>
    </fieldset>
    <p class="crop-status" role="status">正在读取画面…</p>
    <footer><button type="button" class="ac-btn ac-btn-secondary" data-crop-cancel>取消</button>
      <button type="button" class="ac-btn ac-btn-primary" data-crop-use disabled>使用裁剪后的封面</button></footer>`;
  document.body.append(dialog);
  const find = selector => dialog.querySelector(selector);
  const canvas = find('canvas'), ratio = find('select'), zoom = find('[data-crop-zoom]');
  const use = find('[data-crop-use]'), controls = find('fieldset'), status = find('[role=status]');
  const image = new Image();
  const localUrl = source instanceof Blob ? URL.createObjectURL(source) : null;
  let size, box, projection, drag, result = null;
  const selectedRatio = () => ratio.value === 'original' ? size.width / size.height : RATIOS.get(ratio.value);
  ratio.value = [...RATIOS.keys(), 'original', 'free'].includes(options.defaultRatio) ? options.defaultRatio : '16:9';

  function render() {
    if (!box) return;
    projection = paintStage(canvas, image, box);
    const magnification = cropZoom(size, box);
    // Keep the slider useful at common magnifications. Precise dimensions and corner drags
    // can zoom all the way down to a single source pixel and extend the slider as needed.
    const full = fitCrop(size, box.width / box.height);
    const maxZoom = Math.max(1, Math.min(full.width, full.height));
    zoom.max = String(Math.min(maxZoom, Math.max(8, Number(zoom.max), magnification)));
    zoom.value = String(magnification);
    find('[data-zoom-value]').value = magnification.toFixed(2) + '×';
    const fixed = selectedRatio(), smallest = fixed && fitCrop(size, fixed, Infinity);
    for (const axis of ['width', 'height']) {
      const input = find('[data-crop-' + axis + ']');
      input.min = fixed ? Math.max(1, Math.round(smallest[axis])) : 1;
      input.max = Math.max(1, Math.round(fixed ? full[axis] : size[axis]));
      input.value = Math.max(1, Math.round(box[axis]));
    }
  }
  function canvasPoint(event) {
    const rect = canvas.getBoundingClientRect();
    return {x:event.clientX - rect.left, y:event.clientY - rect.top};
  }
  function targetAt(event, point) {
    return hitTest(point, projection.selected, event.pointerType === 'touch' ? 20 : 11);
  }
  canvas.onpointerdown = event => {
    if (!projection || drag || controls.disabled || event.button !== 0) return;
    const point = canvasPoint(event), target = targetAt(event, point);
    if (!target) return;
    canvas.focus(); canvas.setPointerCapture(event.pointerId);
    drag = {id:event.pointerId, target, point, scale:projection.scale, box};
    canvas.dataset.intent = target === 'move' ? 'moving' : target;
    event.preventDefault();
  };
  canvas.onpointermove = event => {
    if (!projection || controls.disabled) return;
    const point = canvasPoint(event);
    if (!drag) { canvas.dataset.intent = targetAt(event, point); return; }
    if (drag.id !== event.pointerId) return;
    const dx = (point.x - drag.point.x) / drag.scale, dy = (point.y - drag.point.y) / drag.scale;
    box = drag.target === 'move' ? moveCrop(size, drag.box, dx, dy)
      : resizeCrop(size, drag.box, drag.target, dx, dy, selectedRatio());
    render();
  };
  canvas.onlostpointercapture = () => { drag = null; delete canvas.dataset.intent; };
  canvas.onpointerup = canvas.onpointercancel = event => {
    if (canvas.hasPointerCapture(event.pointerId)) canvas.releasePointerCapture(event.pointerId);
  };
  canvas.onkeydown = event => {
    if (!box || controls.disabled) return;
    const vectors = {ArrowLeft:[-1,0], ArrowRight:[1,0], ArrowUp:[0,-1], ArrowDown:[0,1]};
    const vector = vectors[event.key];
    if (!vector) return;
    event.preventDefault();
    const step = event.shiftKey ? 10 : 1;
    box = moveCrop(size, box, vector[0] * step, vector[1] * step);
    render();
  };
  ratio.onchange = () => {
    if (selectedRatio()) box = fitCrop(size, selectedRatio(), cropZoom(size, box), centerOf(box));
    render();
  };
  zoom.oninput = () => {
    box = fitCrop(size, box.width / box.height, Number(zoom.value), centerOf(box));
    render();
  };
  for (const axis of ['width', 'height']) {
    const input = find('[data-crop-' + axis + ']');
    input.onchange = () => {
      if (Number.isFinite(input.valueAsNumber) && input.valueAsNumber > 0) {
        box = setCropDimension(size, box, axis, input.valueAsNumber, selectedRatio());
      }
      render();
    };
    input.onkeydown = event => { if (event.key === 'Enter') input.blur(); };
  }
  let observer;
  const completion = new Promise(resolve => dialog.addEventListener('close', () => {
    observer?.disconnect();
    image.onload = image.onerror = null;
    image.removeAttribute('src');
    if (localUrl) URL.revokeObjectURL(localUrl);
    dialog.remove();
    resolve(result);
  }, {once:true}));
  dialog.onkeydown = event => event.stopPropagation();
  find('[data-crop-cancel]').onclick = () => dialog.close();
  use.onclick = async () => {
    if (!box || use.disabled) return;
    controls.disabled = use.disabled = true;
    status.textContent = '正在生成封面…';
    try {
      const jpeg = await encodeCoverCrop(image, box, options);
      if (dialog.open) { result = jpeg; dialog.close(); }
    } catch {
      if (dialog.open) {
        controls.disabled = use.disabled = false;
        status.textContent = '无法生成裁剪封面，请重新选择可以读取的图片或视频。';
      }
    }
  };
  dialog.showModal();
  observer = new ResizeObserver(render);
  observer.observe(canvas);
  image.onload = () => {
    size = {width:image.naturalWidth, height:image.naturalHeight};
    box = fitCrop(size, selectedRatio() || size.width / size.height);
    controls.disabled = use.disabled = false;
    status.textContent = '';
    render();
  };
  image.onerror = () => { status.textContent = '无法读取这张画面，请重新选择图片或视频。'; };
  if (!localUrl && /^https?:/i.test(source) && new URL(source).origin !== location.origin) image.crossOrigin = 'anonymous';
  image.src = localUrl || source;
  return completion;
}
