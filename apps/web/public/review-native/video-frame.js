import {cropCoverImage} from './cover-crop.js';

export function frameTime(seconds) {
  const whole = Math.floor(seconds);
  return Math.floor(whole / 60) + ':' + String(whole % 60).padStart(2, '0') + '.' +
    String(Math.floor((seconds - whole) * 10));
}

// Keep the decoded frame at source resolution until the user confirms the crop.
export function captureVideoFrame(video) {
  if (video.seeking || video.readyState < 2 || !video.videoWidth || !video.videoHeight) {
    throw new Error('画面正在加载，请稍后再选取。');
  }
  video.pause();
  const canvas = document.createElement('canvas');
  canvas.width = video.videoWidth;
  canvas.height = video.videoHeight;
  const context = canvas.getContext('2d');
  if (!context) throw new Error('浏览器无法截取这帧画面。');
  context.drawImage(video, 0, 0);
  return new Promise((resolve, reject) => canvas.toBlob(blob => {
    if (blob) resolve(blob);
    else reject(new Error('未能读取这帧画面。'));
  }, 'image/png'));
}

export function chooseVideoFrame(source, cropOptions = {}) {
  const dialog = document.createElement('dialog');
  dialog.className = 'journey-frame-dialog';
  dialog.setAttribute('aria-label', '从视频选取封面');
  dialog.innerHTML = `<h2>从视频选取封面</h2><video muted playsinline preload="auto"></video>
    <label>拖动选帧 <output>0:00.0</output><input type="range" min="0" max="0" step="0.05" value="0" disabled></label>
    <p role="status">正在读取视频…</p><footer><button type="button" class="ac-btn ac-btn-secondary" data-cancel>取消</button>
    <button type="button" class="ac-btn ac-btn-primary" data-use disabled>下一步：裁剪封面</button></footer>`;
  document.body.append(dialog);
  const video = dialog.querySelector('video'), slider = dialog.querySelector('input');
  const use = dialog.querySelector('[data-use]'), status = dialog.querySelector('[role=status]');
  const output = dialog.querySelector('output');
  const local = source instanceof Blob ? URL.createObjectURL(source) : null;
  return new Promise(resolve => {
    let result = null;
    let choosingCrop = false;
    function ready() {
      slider.disabled = choosingCrop || !Number.isFinite(video.duration) || video.duration <= 0;
      use.disabled = slider.disabled || video.seeking || video.readyState < 2 || !video.videoWidth;
      if (!slider.disabled) slider.max = String(Math.max(0, video.duration - 0.001));
      if (!use.disabled) status.textContent = '';
      output.value = frameTime(video.currentTime || 0);
    }
    dialog.addEventListener('close', () => {
      video.pause(); video.removeAttribute('src'); video.load();
      if (local) URL.revokeObjectURL(local);
      dialog.remove();
      resolve(result);
    }, {once:true});
    dialog.onkeydown = event => event.stopPropagation();
    dialog.querySelector('[data-cancel]').onclick = () => dialog.close();
    slider.oninput = () => { video.currentTime = Number(slider.value); ready(); };
    video.onloadedmetadata = video.onloadeddata = video.onseeked = video.onseeking = ready;
    video.onerror = () => { use.disabled = slider.disabled = true; status.textContent = '无法读取这个视频，请使用浏览器支持的视频文件。'; };
    use.onclick = async () => {
      if (choosingCrop || use.disabled) return;
      choosingCrop = true;
      ready();
      try {
        const frame = await captureVideoFrame(video);
        if (!dialog.open) return;
        const cropped = await cropCoverImage(frame, cropOptions);
        if (cropped && dialog.open) {
          result = cropped;
          dialog.close();
        }
      } catch {
        if (dialog.open) status.textContent = '无法截取这个视频，请选择浏览器可读取的本地文件。';
      } finally {
        choosingCrop = false;
        if (dialog.open) {
          slider.disabled = false;
          use.disabled = video.seeking || video.readyState < 2;
          use.focus();
        }
      }
    };
    dialog.showModal();
    video.src = local || source;
  });
}
