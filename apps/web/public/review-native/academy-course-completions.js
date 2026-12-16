import {escapeHtml as e} from './core.js?v=20261030-member-action-spacing';

const endpoint='/api/review-native/course-completions';
const keyOf=row=>JSON.stringify([row.courseId,row.learnerId,row.revision,row.reviewKey]);

export function createCourseCompletions({request,refresh,reloadWorkspace,isActive,toast}) {
  let entries=null, filter='pending', error='', epoch=0, approving='';

  function reset() {
    epoch++;
    entries=null;filter='pending';error='';approving='';
  }
  async function load() {
    if(approving) return;
    const token=++epoch;
    try {
      const result=await request(endpoint);
      if(token===epoch){entries=result.entries;error='';}
    } catch(err){
      if(token===epoch){entries=null;error=err.message;}
    }
  }
  function render() {
    const alert=error?`<p class="ac-notice ac-notice-warning" role="alert">${e(error)}</p>`:'';
    const tabs=[['pending','待审核'],['approved','已通过']].map(([id,label])=>{
      const count=entries?.filter(row=>row.status===id).length;
      return `<button type="button" data-completion-filter="${id}" aria-pressed="${filter===id}" class="ac-tab ${filter===id?'active':''}">${label}${count===undefined?'':'（'+count+'）'}</button>`;
    }).join('');
    const toolbar=`<div class="ac-toolbar"><div class="ac-type-tabs" aria-label="课程完成审核状态">${tabs}</div><button type="button" class="ac-btn ac-btn-secondary" data-completion-reload>刷新</button></div>`;
    if (!entries) return toolbar+(alert || '<div class="ac-empty" role="status">正在读取课程完成记录…</div>');
    const approved=filter==='approved';
    const rows=entries.filter(row=>row.status===filter).map(row=>{
      const key=keyOf(row);
      const granted=Number(row.awardedXp || 0);
      const date=row.reviewedAt ? new Date(row.reviewedAt).toLocaleString('zh-CN',{hour12:false}):'—';
      const action=approved?(row.manual?'手动结课 · ':row.legacy?'历史结算 · ':'')+e(date):`<button type="button" class="ac-btn ac-btn-primary" data-completion-approve="${e(key)}" ${approving?'disabled':''}>${approving===key?'正在审核…':'审核通过'}</button>`;
      const assignments=row.legacy?'按原结课规则':row.assignmentCount ? `${Number(row.passedAssignmentCount ?? row.assignmentCount)} / ${Number(row.assignmentCount)} 项已通过` : '未布置';
      const reward=approved||row.alreadyPaid?'已发 '+granted:Number(row.rewardXp);
      return `<tr><td>${e(row.learnerName)}</td><td>${e(row.courseTitle)}</td><td>${Number(row.completedMaterialCount ?? row.materialCount)} / ${Number(row.materialCount)} 项已学完</td>
        <td>${assignments}</td><td>${reward} 经验${!approved && row.alreadyPaid?'（不重复发放）':''}</td><td>${action}</td></tr>`;
    }).join('');
    if(!rows) return toolbar+alert+`<div class="ac-empty">${approved?'暂无已通过的课程完成记录':'暂无待审核的课程完成记录'}</div>`;
    return toolbar+alert+`<div class="ac-table-wrap"><table class="ac-table aw-table"><thead><tr>
      <th>学员</th><th>课程</th><th>学习材料</th><th>课后作业</th><th>整课奖励</th><th>${approved?'审核时间':'操作'}</th>
      </tr></thead><tbody>${rows}</tbody></table></div>`;
  }
  async function approve(row) {
    if(approving || !isActive() || row.status!=='pending') return;
    const token=++epoch;
    approving=keyOf(row);error='';refresh();
    try {
      const result=await request(endpoint,{courseId:row.courseId,learnerId:row.learnerId,revision:row.revision,reviewKey:row.reviewKey});
      if(token!==epoch)return;
      entries=result.entries;
      approving='';
      if(isActive()){refresh();toast('课程完成审核已通过');}
      await reloadWorkspace();
    } catch(err) {
      if(token!==epoch)return;
      error=err.message;
      if(err.status===403) entries=null;
    } finally {
      if(token===epoch){approving='';if(isActive())refresh();}
    }
  }
  function bind(root) {
    root.querySelectorAll('[data-completion-filter]').forEach(button=>button.onclick=()=>{
      filter=button.dataset.completionFilter;refresh();
    });
    root.querySelector('[data-completion-reload]')?.addEventListener('click',async()=>{
      await load();if(isActive())refresh();
    });
    root.querySelectorAll('[data-completion-approve]').forEach(button=>button.onclick=()=>{
      const row=entries?.find(item=>keyOf(item)===button.dataset.completionApprove);
      if(row)return approve(row);
    });
  }
  return {render,load,bind,reset};
}
