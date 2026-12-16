import { escapeHtml as e } from './core.js?v=20261030-member-action-spacing';
import { showFieldError } from './field-feedback.js';

const labels = {
  auto:'恢复自动', not_started:'未开始', learning:'学习中', completed:'已完成',
  todo:'待完成', doing:'正在做', returned:'未及格', passed:'已及格', awaiting_xp:'已及格',
  submitted:'待审核', sync_pending:'等待飞书结果',
};
const description = value => labels[value] || '—';
const time = value => new Date(value).toLocaleString('zh-CN',{hour12:false});
const courseOptions = ['not_started','learning','completed'];
const options = {course:courseOptions,material:courseOptions,duration:['completed'],
  assessment:['todo','returned','passed'],homework:['todo','returned','passed']};

function selectStatus(step) {
  const auto = step.manual ? '恢复自动' : '自动';
  return `<select data-status-key="${e(step.key)}" data-previous="${e(step.manual || 'auto')}"
      aria-label="${e(step.label)}状态" class="aw-status-select">
    <option value="auto">${auto} · ${description(step.actual)}</option>
    ${options[step.kind].map(value=>`<option value="${value}"${step.manual===value?' selected':''}>${description(value)}</option>`).join('')}
  </select>`;
}

function stepList(steps) {
  let chapter='';
  return steps.map(step=>{
    const heading = chapter !== step.chapter ? `<h4>${e(step.chapter)}</h4>` : '';
    chapter=step.chapter;
    return `${heading}<div class="aw-status-item">
      <div><strong>${e(step.label)}</strong><small>${e(step.name)}</small></div>
      <div class="aw-status-current">${description(step.status)}${step.manual?'<small>管理员设置</small>':''}</div>
      ${selectStatus(step)}
    </div>`;
  }).join('');
}

function history(items) {
  if (!items.length) return '';
  return `<details class="aw-status-history"><summary>调整记录（最近 ${items.length} 次）</summary>
    ${items.map(item=>`<article><strong>${e(item.actor)}</strong> <time>${e(time(item.time))}</time>
      ${item.changes.map(change=>`<p>${e(change.label)}${change.name?' · '+e(change.name):''}　${description(change.before)} → ${change.choice==='auto'?'恢复自动（'+description(change.after)+'）':description(change.after)}</p>`).join('')}
      <p class="ac-muted">${e(item.reason)}</p>${item.awardedXp?`<small>发放 ${Number(item.awardedXp)} 经验</small>`:''}</article>`).join('')}
  </details>`;
}

export function rewardMessage(detail, choice) {
  if (detail.legacy) return '旧版单项课程没有配置课程经验，调整状态不会发放经验。';
  if (choice === 'completed' && detail.manual !== 'completed') {
    if (detail.creditedXp != null) return `直接结课，无需终审。已发放 ${Number(detail.creditedXp)} 经验，本次不重复发放。`;
    return detail.rewardXp ? `直接结课，无需终审。保存后将发放 ${Number(detail.rewardXp)} 经验。` : '直接结课，无需终审。本课程的奖励为 0 经验。';
  }
  if (choice === 'learning' || choice === 'not_started') {
    return `整课将保持“${description(choice)}”，恢复自动后再按学习记录判断。${detail.creditedXp!=null?'保留已发放的 '+Number(detail.creditedXp)+' 经验。':''}`;
  }
  if (detail.status==='completed' && (choice==='completed' || detail.actual==='completed')) {
    return '该学员已结课。仅调整单项不会取消结课或收回经验。';
  }
  return '单项调整会更新学习进度。整课按自动规则完成时，仍需进行课程完成审核。';
}

export function statusForm(detail) {
  const whole = {key:'course',label:'整门课程',kind:'course',manual:detail.manual,actual:detail.actual};
  return `<form class="aw-status-form" novalidate>
    <fieldset><legend class="aw-status-person">${e(detail.learnerName)} <span>·</span> ${e(detail.courseTitle)}</legend>
      <section class="aw-course-setting">
        <div><strong>整门课程</strong><span class="aw-status-percent">${Math.round(detail.percent)}%</span>
          <small>${e(detail.stage.label)}${detail.manual?' · 管理员设置':''}</small>
        </div>${selectStatus(whole)}
      </section>
      <p class="aw-status-reward" role="status" data-aw-reward>${e(rewardMessage(detail,detail.manual || 'auto'))}</p>
      ${detail.steps.length ? `<section class="aw-status-steps" aria-label="学习项目">
        <div class="aw-status-head"><span>学习项目</span><span>当前状态</span><span>调整为</span></div>
        ${stepList(detail.steps)}</section>` : ''}
      <p class="aw-status-explain">管理员设置优先于自动同步和课程更新。原始学习记录与成绩保留，选择“恢复自动”可取消指定状态。</p>
      <label class="ac-field"><span>调整原因 <b class="required">必填</b></span>
        <textarea name="reason" rows="2" required maxlength="300" placeholder="请简要说明修改原因，最多 300 字"></textarea>
      </label>
      ${history(detail.history)}
    </fieldset>
    <p class="ac-inline-error" role="alert" data-aw-error></p>
    <footer class="ac-modal-footer">
      <span class="ac-muted" data-aw-change-count aria-live="polite"></span>
      <button type="button" class="ac-btn ac-btn-secondary" data-aw-cancel-status>取消</button>
      <button type="submit" class="ac-btn ac-btn-primary" disabled>保存修改</button>
    </footer>
  </form>`;
}

export function openLearningStatus({button,dialog,ui,request,reload}) {
  const target = {courseId:button.dataset.awAdjust,learnerId:button.dataset.learnerId,
    courseRevision:Number(button.dataset.courseRevision),legacy:button.dataset.legacy==='true'};
  dialog('<h2 id="aw-status-heading">修改学习状态</h2><div data-status-content><p role="status">正在读取学习记录…</p></div>',async modal=>{
    modal.classList.add('aw-status-modal');
    modal.setAttribute('aria-labelledby','aw-status-heading');
    const content=modal.querySelector('[data-status-content]');
    let closed=false;
    modal.addEventListener('review-close',()=>{closed=true;},{once:true});
    let detail;
    try { detail=await request({...target,action:'progressDetail'}); }
    catch (error) {
      if (closed) return;
      content.innerHTML=`<p role="alert" class="ac-inline-error">${e(error.message)}</p>
        <button class="ac-btn ac-btn-secondary" type="button">关闭并刷新列表</button>`;
      content.querySelector('button').onclick=()=>{ui.closeModal();void reload();};
      return;
    }
    if (closed || !modal.isConnected) return;
    content.innerHTML=statusForm(detail);
    const form=content.querySelector('form'), fields=form.querySelector('fieldset');
    const selects=[...form.querySelectorAll('[data-status-key]')];
    const whole=selects[0], reason=form.elements.reason, error=form.querySelector('[data-aw-error]');
    const submit=form.querySelector('[type=submit]'), cancel=form.querySelector('[data-aw-cancel-status]');
    cancel.onclick=ui.closeModal;
    const changes=()=>Object.fromEntries(selects.filter(el=>el.value!==el.dataset.previous).map(el=>[el.dataset.statusKey,el.value]));
    let pendingRequest;
    function update() {
      const diff=changes(), count=Object.keys(diff).length;
      for(const el of selects)el.closest('section.aw-course-setting,.aw-status-item').classList.toggle('is-changed',el.value!==el.dataset.previous);
      form.querySelector('[data-aw-reward]').textContent=rewardMessage(detail,whole.value);
      form.querySelector('[data-aw-change-count]').textContent=count?`已修改 ${count} 项`:'';
      const grant=diff.course==='completed' && detail.creditedXp==null && detail.rewardXp>0;
      submit.textContent=grant ? `确认结课并发放 ${detail.rewardXp} 经验` : '保存修改';
      submit.disabled=!count;
    }
    form.onchange=update;
    whole.focus({preventScroll:true});
    form.onsubmit=async event=>{
      event.preventDefault();
      if(modal.dataset.operationPending==='true' || submit.disabled)return;
      if(!reason.value.trim()) {showFieldError(reason,'请填写调整原因。');return;}
      const payload={...target,action:'adjustProgress',versionKey:detail.versionKey,changes:changes(),reason:reason.value.trim()};
      const signature=JSON.stringify(payload);
      if(pendingRequest?.signature!==signature)pendingRequest={signature,id:crypto.randomUUID()};
      modal.dataset.operationPending='true';
      modal.setAttribute('aria-busy','true');
      fields.disabled=submit.disabled=cancel.disabled=true;
      submit.textContent='保存中…';
      error.textContent='';
      let result;
      try {result=await request({...payload,requestId:pendingRequest.id});}
      catch (err) {
        error.textContent=err.message || '保存失败，请稍后重试。';
        cancel.disabled=false;
        if (err.status===409 || err.status===403 || err.status===404) {
          submit.hidden=true;
          cancel.textContent='关闭并刷新列表';
          cancel.onclick=()=>{ui.closeModal();void reload();};
        } else {
          fields.disabled=false;
          update();
        }
        error.scrollIntoView({block:'nearest'});
        return;
      } finally {
        delete modal.dataset.operationPending;
        modal.removeAttribute('aria-busy');
      }
      ui.closeModal();
      ui.toast(result.awardedXp ? `已完成课程，已发放 ${result.awardedXp} 经验` : '学习状态已更新');
      await reload();
    };
  });
}
