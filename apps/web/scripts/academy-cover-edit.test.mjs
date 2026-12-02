import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';

const source = readFileSync(new URL('../public/review-native/academy-workspace-cover.js', import.meta.url), 'utf8')
  .replace(/^import .*;$/gm, '').replace(/^export /gm, '');

function coverForm() {
  const controls = new Map();
  function find(selector) {
    if (!controls.has(selector)) {
      controls.set(selector, {addEventListener(type, handler) { this['on' + type] = handler; }});
    }
    return controls.get(selector);
  }
  const form = {isConnected:true, querySelector: () => ({querySelector: selector => selector === '[data-aw-preview-media]' ? null : find(selector)})};
  const originalCover = {assetId:'original-cover'};
  const video = find('[data-aw-frame-video]');
  video.pause = () => { video.paused = true; };
  const still = new Blob(['original video frame'], {type:'image/png'});
  const captured = new File(['video'], 'demo.webm', {type:'video/webm'});
  const jpeg = 'data:image/jpeg;base64,' + btoa('cropped cover');
  const calls = {crop:[], frames:[], uploaded:[], errors:[]};
  let selected = jpeg;
  const editor = {coverVideoId:'clip', coverTime:4, course:{
    cover:originalCover, materials:[
      {id:'clip',kind:'video',url:'/asset/video'},
      {id:'photo',kind:'image',url:'/asset/photo'}
    ]
  }};
  const globals = {
    File, Uint8Array, atob, URL, location:{origin:'http://localhost'},
    cropCoverImage:async (image, options) => { calls.crop.push({image,options}); return selected; },
    captureVideoFrame:async player => { assert.equal(player,video); assert.ok(player.paused); return still; },
    chooseVideoFrame:async (file,options) => { calls.frames.push({file,options}); return selected; },
    uploadAcademyAsset:async file => { calls.uploaded.push(file); return {assetId:'cropped-cover'}; },
    showFieldError:(_button,message) => calls.errors.push(message)
  };
  const {bindCourseCover} = vm.runInNewContext(source + '\n;({bindCourseCover});',globals);
  bindCourseCover(form,editor,{work:async task => task(),redraw() {}});
  return {editor,form,find,calls,originalCover,video,still,captured,setSelected(value) { selected = value; }};
}

test('in-editor video retains the old cover and selected time on cancel, then uploads cropped JPEG bytes on confirm', async () => {
  const h = coverForm();
  const use = h.find('[data-aw-frame-use]');
  h.setSelected(null);
  await use.onclick();
  assert.equal(h.editor.course.cover,h.originalCover);
  assert.equal(h.editor.coverVideoId,'clip');
  assert.equal(h.editor.coverTime,4);
  assert.equal(h.calls.uploaded.length,0);
  assert.equal(h.calls.crop[0].image,h.still);
  assert.equal(h.calls.crop[0].options.defaultRatio,'16:9');
  h.setSelected('data:image/jpeg;base64,' + btoa('chosen region'));
  await use.onclick();
  assert.equal(h.calls.uploaded.length,1);
  assert.equal(await h.calls.uploaded[0].text(),'chosen region');
  assert.equal(h.calls.uploaded[0].type,'image/jpeg');
  assert.equal(h.editor.course.cover.assetId,'cropped-cover');
  assert.equal(h.editor.coverVideoId,null);
});

test('local video selection uses the two-stage frame picker once and stores its cropped result', async () => {
  const h = coverForm();
  const input = h.find('[data-local-frame-file]');
  input.files = [h.captured];
  await input.onchange();
  assert.equal(h.calls.frames[0].file,h.captured);
  assert.equal(h.calls.frames[0].options.maxDimension,1920);
  assert.equal(h.calls.crop.length,0);
  assert.equal(await h.calls.uploaded[0].text(),'cropped cover');
});

test('image upload and existing-cover edits use the cropper, without modifying the source file', async () => {
  const h = coverForm();
  const image = new File(['original image'], 'source.png', {type:'image/png'});
  const input = h.find('[data-aw-cover-file]');
  input.files = [image];
  await input.onchange();
  assert.equal(h.calls.crop[0].image,image);
  assert.equal(await h.calls.uploaded[0].text(),'cropped cover');
  assert.equal(await image.text(),'original image');
  await h.find('[data-aw-cover-crop]').onclick();
  assert.equal(h.calls.crop[1].image,'/api/review-native/content-assets/cropped-cover');
  h.form.isConnected = false;
  await input.onchange();
  assert.equal(h.calls.uploaded.length,2);
});

test('cancel cropping a course material image preserves the old cover and picker selection', async () => {
  const h = coverForm();
  h.setSelected(null);
  const select = h.find('[data-aw-cover-image]');
  select.value = 'photo';
  await select.onchange({target:select});
  assert.equal(h.calls.crop[0].image,'/asset/photo');
  assert.equal(select.value,'');
  assert.equal(h.editor.course.cover,h.originalCover);
  assert.equal(h.calls.uploaded.length,0);
});
