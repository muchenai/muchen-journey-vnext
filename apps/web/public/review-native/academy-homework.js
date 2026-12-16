import {escapeHtml as e} from './core.js?v=20261030-member-action-spacing';
import {chapterOptions,homeworkDetail,homeworkEditor,homeworkIssue,homeworkList,homeworkManager,homeworkResources} from './academy-homework-view.js?v=20261216-form-titles';
import {bindAssignmentMaterials, formTitleIssues, formTitleServerIssue} from './assignment-materials.js?v=20261216-form-titles';
import {showFieldError} from './field-feedback.js';

import {reviewCommand, reviewCourses, reviewPublishers, reviewRows, standaloneReview, stages, typeLabel} from './academy-homework-reviews.js?v=20261210-feishu-results';
const endpoint='/api/review-native/academy-homework';

function initialFilter() {
  const queue=typeof location==='undefined'?'':new URLSearchParams(location.search).get('queue');
  return queue==='history'?'history':'submitted';
}

function filePayload(file) {
  if (file.id) return Promise.resolve({id:file.id});
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve({name:file.name,data:String(reader.result).split(',')[1]});
    reader.onerror=()=>reject(new Error('无法读取「'+file.name+'」，请重新选择文件。'));
    reader.readAsDataURL(file);
  });
}

export function createHomeworkAdmin({request,dialog,ui,isActive}) {
  let data=null, error='', filter=initialFilter(), courseId='', publisherId='', epoch=0, pending=null, modal=null;
  function render() { return homeworkList(data,filter,error,courseId,publisherId); }
  function applySnapshot(result) {
    data={...result,resultsSync:result.resultsSync || data?.resultsSync};error='';
    if(courseId && !reviewCourses(result).has(courseId))courseId='';
    if(publisherId && !reviewPublishers(result).has(publisherId))publisherId='';
  }
  function load() {
    if (pending) return pending;
    const token=epoch;
    pending=Promise.all([request(endpoint),request('/api/review-native/academy-results').catch(()=>({enabled:false,error:'无法读取成绩同步状态，请重试。'}))]).then(([result,resultsSync])=>{
      result.resultsSync=resultsSync;
      if (token===epoch)applySnapshot(result);
    }).catch(err=>{
      if (token===epoch) {data=null;error=err.message;}
    }).finally(()=>{if(token===epoch) pending=null;});
    return pending;
  }
  function launch(html,onReady) {
    dialog(html,element=>{
      modal=element;
      const heading=element.querySelector('h2');
      if (heading) {heading.id='hw-dialog-title';element.setAttribute('aria-labelledby',heading.id);}
      element.addEventListener('review-close',()=>{if(modal===element)modal=null;},{once:true});
      onReady?.(element);
    });
  }
  function reset() {
    epoch++;data=null;pending=null;error='';filter=initialFilter();courseId='';publisherId='';
    if(modal?.isConnected)ui.closeModal();
  }
  function setError(element,message) {
    const field=element.querySelector('[data-hw-error]');
    field.textContent=message;
    if(message)field.scrollIntoView({block:'nearest'});
  }
  async function submit(element,makeBody,success,onError) {
    if (element.dataset.operationPending==='true') return;
    const token=++epoch;
    pending=null;
    element.dataset.operationPending='true';
    const controls=[...element.querySelectorAll('input,button,textarea,select')].filter(c=>!c.disabled);
    controls.forEach(c=>c.disabled=true);
    setError(element,'');
    try {
      const result=await request(endpoint,await makeBody());
      if (token!==epoch) return;
      applySnapshot(result);
      delete element.dataset.operationPending;
      if (element.isConnected && isActive()) success();
    } catch(err) {
      if (element.isConnected && !onError?.(err)) setError(element,err.message);
    } finally {
      delete element.dataset.operationPending;
      controls.forEach(c=>c.disabled=false);
    }
  }
  function manage() {
    if (!data) {if(error)ui.toast(error);return;}
    if (!data.canPublish) return;
    launch(homeworkManager(data),element=>{
      element.querySelector('[data-hw-create]').onclick=()=>{
        if(data?.courses.length)edit({id:crypto.randomUUID(),revision:0,courseId:data.courses[0].id,chapterId:'',title:'',text:'',links:[],files:[],scope:'all',learnerIds:[],xp:20,type:'assignment',reviewMode:'manual'});
      };
      element.querySelectorAll('[data-hw-open]').forEach(b=>b.onclick=()=>{
        const work=data?.works.find(w=>w.id===b.dataset.hwOpen);
        if(work){if(work.status==='draft')edit(work);else detail(work);}
      });
    });
  }
  function edit(work,conflict) {
    if (!data || !data.canPublish) return;
    const files=[...work.files], links=[...work.links], linkTitles={...(work.linkTitles||{})}, linkKinds={...(work.linkKinds||{})};
    launch(homeworkEditor(work,data),element=>{
      const form=element.querySelector('form'), f=form.elements;
      const selectedCourse=()=>data.courses.find(c=>c.id===f.courseId.value);
      const selectedPeople=()=>[...form.querySelectorAll('[name="learner"]:checked')].map(input=>input.value);
      function updateCount() {
        const individual=f.scope.value==='selected';
        form.querySelector('[data-hw-people]').hidden=!individual;
        form.querySelector('[data-hw-count]').textContent='接收人数：'+(individual?selectedPeople().length:data.learners.length)+' 人';
      }
      const materials=bindAssignmentMaterials(form.querySelector('[data-brief-tools]'),{
        links, linkTitles, linkKinds, files, draft:{}, addFiles:incoming=>files.push(...incoming),
      });
      if (conflict) queueMicrotask(()=>{
        if (element.isConnected) showFieldError(form.querySelector(conflict.selector),conflict.message);
      });
      f.chapterId.innerHTML=chapterOptions(selectedCourse(),work.chapterId);
      f.courseId.onchange=()=>{f.chapterId.innerHTML=chapterOptions(selectedCourse(),'');};
      form.querySelector('[data-hw-find]').oninput=event=>{
        const needle=event.target.value.trim().toLocaleLowerCase();
        form.querySelectorAll('.hw-roster label').forEach(label=>label.hidden=!label.textContent.toLocaleLowerCase().includes(needle));
      };
      form.addEventListener('change',updateCount);
      updateCount();
      form.onsubmit=event=>{
        event.preventDefault();
        if (!materials.commitLink()) return;
        const intent=event.submitter?.value==='draft'?'draft':'publish';
        const payload={id:work.id,revision:work.revision,courseId:f.courseId.value,chapterId:f.chapterId.value||null,
          title:f.title.value.trim(),text:f.text.value.trim(),links,linkTitles,linkKinds,reviewerId:f.reviewerId.value||null,
          files,scope:f.scope.value,learnerIds:f.scope.value==='selected'?selectedPeople():[],xp:0,type:work.type||'assignment',reviewMode:'manual'};
        const issue=homeworkIssue(payload,intent,data.reviewers);
        if (issue) {
          const field=intent==='publish' && formTitleIssues(payload)[0];
          if (field?.message===issue) {
            setError(element,'');
            showFieldError(form.querySelector(field.selector),issue);
          } else setError(element,issue);
          return;
        }
        if(intent==='draft') save(element,payload,intent); else confirm(payload);
      };
    });
  }
  function save(element,work,intent) {
    return submit(element,async()=>({action:'save',intent,work:{...work,files:await Promise.all(work.files.map(filePayload))}}),()=>{
      ui.closeModal();ui.refresh();
      ui.toast(intent==='draft'?'作业草稿已保存':'作业已布置');
      const published=data.works.find(w=>w.id===work.id);
      if(intent==='publish' && published) detail(published);else manage();
    },err=>{
      const conflict=intent==='publish' && formTitleServerIssue(work,err.message);
      if (!conflict) return false;
      edit(work,conflict);
      return true;
    });
  }
  function confirm(work) {
    const course=data.courses.find(c=>c.id===work.courseId);
    const people=work.scope==='all'?data.learners:data.learners.filter(p=>work.learnerIds.includes(p.id));
    const chapter=course?.chapters.find(c=>c.id===work.chapterId);
    const reviewer=data.reviewers.find(person=>person.id===work.reviewerId);
    launch(`<h2>确认布置作业</h2><div class="ac-modal-body"><h3>${e(work.title)}</h3><p class="ac-muted">${e(course?.title)} · ${e(chapter?.title||'整门课程')} · ${typeLabel(work.type)} · ${work.xp} 经验</p>
      <p>作业审核人 · ${e(reviewer?.name)}</p>${homeworkResources(work.text,work.links,work.files,'homework-files',work.linkTitles)}
      <h3>接收学员（${people.length}）</h3><p class="hw-names">${people.map(p=>e(p.name)).join('、')||'当前没有可接收此作业的学员。'}</p>
      <p class="ac-muted">布置后，学员可在 AI 学院的「我的作业」查看。</p></div><p class="ac-inline-error" role="alert" data-hw-error></p>
      <footer class="ac-modal-footer"><button type="button" class="ac-btn ac-btn-secondary" data-hw-back>返回修改</button><button type="button" class="ac-btn ac-btn-primary" data-hw-confirm ${people.length?'':'disabled'}>确认布置</button></footer>`,element=>{
      element.querySelector('[data-hw-back]').onclick=()=>edit(work);
      element.querySelector('[data-hw-confirm]').onclick=()=>save(element,work,'publish');
    });
  }
  function detail(work) {
    launch(homeworkDetail(work),element=>{
      element.querySelectorAll('[data-hw-review]').forEach(b=>b.onclick=()=>{
        const person=work.recipients.find(p=>p.id===b.dataset.hwReview);
        if(work.canReview!==false && person?.submission)grade(standaloneReview(work,person),work.id);
      });
    });
  }
  function grade(entry, backToWork) {
    const s=entry.submission, marking=!entry.readOnly && s.status==='submitted';
    const heading=marking?'作业审核':'审核记录';
    const note=(label,value)=>value?`<p class="aw-preserve"><strong>${label}</strong> · ${e(value)}</p>`:'';
    const time=value=>value && Number.isFinite(Date.parse(value))?new Date(value).toLocaleString('zh-CN',{hour12:false}):'';
    const feedback=marking?'<label class="ac-field">作业审核意见<textarea name="feedback" maxlength="4000" rows="2" placeholder="退回时请说明需要修改的地方"></textarea></label>':'';
    launch(`<h2>${heading}</h2><div class="ac-modal-body"><h3>${e(entry.title)}</h3><p class="ac-muted">${e(entry.courseTitle)} · ${typeLabel(entry.type)} · 学员 ${e(entry.learnerName)} · 指定审核人 ${e(entry.reviewerName || '课程负责人')}</p>
      ${entry.id && entry.prompt?note('作业要求',entry.prompt):''}<h3>学员提交</h3>${homeworkResources(s.text,s.links||[],s.files||[],entry.id?'homework-files':'course-answers')}
      ${s.feishuResult?note('套题',s.feishuResult.quizSet)+note('飞书结果',s.feishuResult.result)+note('分数',String(s.feishuResult.score ?? '—'))+note('表单提交时间',time(s.submittedAt || s.time)):''}
      <p>${stages[s.status]||''} · 课程经验由整课完成审核统一发放</p>
      ${note('作业审核时间',time(s.reviewedAt))}${note('作业审核意见',s.feedback)}${note('经验核准时间',time(s.xpReviewedAt))}${note('经验核准说明',s.xpFeedback)}
      ${feedback}
      </div><p data-hw-error class="ac-inline-error" role="alert"></p><footer class="ac-modal-footer">
      <button type="button" class="ac-btn ac-btn-secondary" data-hw-back>返回</button>
      ${marking?'<button type="button" class="ac-btn ac-btn-secondary" data-hw-decision="return">退回修改</button><button type="button" class="ac-btn ac-btn-primary" data-hw-decision="pass">通过作业</button>':''}
      </footer>`,element=>{
      element.querySelector('[data-hw-back]').onclick=()=>{
        const work=backToWork && data.works.find(w=>w.id===backToWork);
        if(work)detail(work);else ui.closeModal();
      };
      element.querySelectorAll('[data-hw-decision]').forEach(b=>b.onclick=()=>{
        const decision=b.dataset.hwDecision, feedback=element.querySelector('[name="feedback"]').value.trim();
        if(decision==='return'&&!feedback){setError(element,'请填写需要修改的地方。');return;}
        void submit(element,()=>reviewCommand(entry,decision,feedback),()=>{
          ui.closeModal();ui.refresh();
          ui.toast(decision==='return'?'作业已退回':'作业已通过');
        });
      });
    });
  }
  function bind(root) {
    root.querySelectorAll('[data-hw-sync]').forEach(b=>b.onclick=async()=>{
      b.disabled=true;
      try {const status=await request('/api/review-native/academy-results',{});await load();if(isActive()){ui.refresh();ui.toast(status.error || '飞书成绩已同步');}}
      catch(err){ui.toast(err.message);}finally{b.disabled=false;}
    });
    root.querySelectorAll('[data-hw-reload]').forEach(b=>b.onclick=async()=>{await load();if(isActive())ui.refresh();});
    root.querySelectorAll('[data-hw-filter]').forEach(b=>b.onclick=()=>{filter=b.dataset.hwFilter;ui.refresh();});
    root.querySelectorAll('[data-hw-course]').forEach(select=>select.onchange=()=>{courseId=select.value;ui.refresh();});
    root.querySelectorAll('[data-hw-publisher]').forEach(select=>select.onchange=()=>{publisherId=select.value;ui.refresh();});
    const entries=new Map((data?reviewRows(data,filter==='history',courseId,publisherId):[]).map(row=>[row.key,row]));
    root.querySelectorAll('[data-hw-entry]').forEach(button=>button.onclick=()=>{
      const row=entries.get(button.dataset.hwEntry);
      if(row)grade(row);
    });
  }
  return {render,load,bind,manage,reset};
}
