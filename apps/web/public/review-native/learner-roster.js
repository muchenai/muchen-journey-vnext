import { escapeHtml as e } from './core.js?v=20261213-novice-completion';

const studyStageLabels = {
  completed: '已完课',
  pending_review: '待完课审核',
  learning: '学习中',
  not_started: '未学习',
};

const studyStageOrder = ['completed', 'pending_review', 'learning', 'not_started'];

const studyStageTones = {
  completed: 'approved',
  pending_review: 'pending',
  learning: 'published',
  not_started: '',
};

const formatDuration = seconds => {
  const total = Math.max(0, Math.floor(Number(seconds) || 0));
  if (!total) return '0 分';
  const hours = Math.floor(total / 3600);
  const mins = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  if (hours > 0) return `${hours} 小时 ${mins} 分`;
  if (mins > 0) return `${mins} 分 ${secs} 秒`;
  return `${secs} 秒`;
};

const formatTime = ts =>
  ts && Number.isFinite(Date.parse(ts)) ? new Date(ts).toLocaleString('zh-CN', { hour12: false }) : '—';

const pill = (label, tone = '') =>
  `<span class="ac-status${tone ? ' ac-status-' + e(tone) : ''}">${e(label)}</span>`;

const optionHtml = (value, label, selected = '') =>
  `<option value="${e(value)}"${value === selected ? ' selected' : ''}>${e(label)}</option>`;

const learnerDepartmentText = learner =>
  (learner.departmentPaths?.length ? learner.departmentPaths : learner.departments || []).filter(Boolean).join('；');

export function normalizeFilters(raw = {}) {
  let courseIds = [];
  if (Array.isArray(raw.courseIds)) {
    courseIds = raw.courseIds.map(v => String(v || '').trim()).filter(v => v && v !== 'all');
  } else if (typeof raw.courseId === 'string' && raw.courseId.trim() && raw.courseId.trim() !== 'all') {
    courseIds = [raw.courseId.trim()];
  }

  const studyStages = [];
  const rawStages = Array.isArray(raw.studyStages)
    ? raw.studyStages
    : (typeof raw.studyStage === 'string' && raw.studyStage.trim() ? [raw.studyStage.trim()] : []);
  for (const item of rawStages) {
    const stage = String(item || '').trim();
    if (!stage || stage === 'all') continue;
    if (stage === 'studied') {
      for (const s of ['completed', 'pending_review', 'learning']) {
        if (!studyStages.includes(s)) studyStages.push(s);
      }
    } else if (!studyStages.includes(stage)) {
      studyStages.push(stage);
    }
  }

  return {
    courseIds,
    studyStages,
    xpFilter: typeof raw.xpFilter === 'string' && raw.xpFilter.trim() ? raw.xpFilter.trim() : 'all',
    viewMode: typeof raw.viewMode === 'string' && raw.viewMode.trim() ? raw.viewMode.trim() : 'detail',
  };
}

export function formatMultiSummary(groupName, selectedValues, coursesMap = new Map()) {
  if (groupName === 'courseId') {
    if (!selectedValues.length) return { text: '全部课程', title: '全部课程' };
    const names = selectedValues.map(id => coursesMap.get(id) || id);
    const full = names.join('、');
    if (names.length === 1) return { text: names[0], title: full };
    if (names.length === 2 && full.length <= 16) return { text: full, title: full };
    return { text: `已选 ${names.length} 门课程`, title: full };
  }
  if (!selectedValues.length) return { text: '全部学习状态', title: '全部学习状态' };
  const labels = selectedValues.map(st => studyStageLabels[st] || st);
  const full = labels.join('、');
  if (labels.length <= 2) return { text: full, title: full };
  return { text: `已选 ${labels.length} 种状态`, title: full };
}

export function normalizeRosterLearners(data) {
  if (Array.isArray(data?.learnerRosterDetails) && data.learnerRosterDetails.length) {
    return data.learnerRosterDetails.map(person => ({
      ...person,
      feishuId: person.feishuId || '',
    }));
  }
  const learners = data?.learners || [];
  if (!learners.length) return [];
  const progressByLearner = new Map();
  for (const row of data?.progress || []) {
    if (!progressByLearner.has(row.learnerId)) progressByLearner.set(row.learnerId, []);
    progressByLearner.get(row.learnerId).push(row);
  }
  return learners.map(person => {
    const profile = person.memberProfile || {};
    const rows = progressByLearner.get(person.id) || [];
    let completed = 0;
    let started = 0;
    let seconds = 0;
    const items = rows.map(r => {
      const stage = r.status === 'passed' || r.studyStatus === 'completed'
        ? 'completed'
        : r.status === 'pending'
          ? 'pending_review'
          : r.studyStatus === 'learning' || (r.status && r.status !== 'not_started')
            ? 'learning'
            : 'not_started';
      if (stage === 'completed') { completed++; started++; }
      else if (stage !== 'not_started') started++;
      const sec = Math.max(0, Math.floor(Number(r.studySeconds ?? r.watchedSeconds) || 0));
      seconds += sec;
      return {
        courseId: r.courseId || '',
        courseTitle: r.courseTitle || '课程',
        percent: Math.max(0, Math.min(100, Math.round(Number(r.percent) || 0))),
        studyStage: stage,
        studySeconds: sec,
        completedChapters: Number(r.completedChapters) || 0,
        chapterCount: Number(r.chapterCount) || 1,
        courseEarnedXp: 0,
        studyUpdatedAt: r.studyUpdatedAt || r.updatedAt || null,
      };
    });
    return {
      id: person.id,
      name: profile.name || person.name || '未命名学员',
      accountName: person.name || '',
      employeeNo: profile.employeeNo || '',
      feishuId: person.feishuId || profile.userId || profile.user_id || profile.openId || profile.open_id || '',
      jobTitle: profile.jobTitle || '',
      departments: profile.departments || [],
      departmentPaths: profile.departmentPaths || [],
      avatar: profile.avatar || '',
      accountType: person.memberProfile ? 'feishu' : 'trial',
      totalCourses: rows.length,
      completedCourses: completed,
      startedCourses: started,
      totalStudySeconds: seconds,
      totalEarnedXp: 0,
      items,
    };
  });
}

function expandCourseEntries(learners) {
  const entries = [];
  for (const learner of learners) {
    if (!learner.items?.length) {
      entries.push({
        learner,
        courseId: '',
        courseTitle: '暂无在架课程记录',
        percent: 0,
        studyStage: 'not_started',
        studySeconds: 0,
        completedChapters: 0,
        chapterCount: 0,
        courseEarnedXp: 0,
        studyUpdatedAt: null,
      });
      continue;
    }
    const seenCourses = new Map();
    for (const item of learner.items) {
      const key = item.courseId || item.courseTitle || '';
      const existing = seenCourses.get(key);
      const itemTs = Date.parse(item.studyUpdatedAt || item.submittedAt || '') || 0;
      if (!existing) {
        seenCourses.set(key, {
          learner,
          courseId: item.courseId || '',
          courseTitle: item.courseTitle || '课程',
          percent: Math.max(0, Math.min(100, Math.round(Number(item.percent) || 0))),
          studyStage: item.studyStage || 'not_started',
          studySeconds: Math.max(0, Math.floor(Number(item.studySeconds) || 0)),
          completedChapters: Number(item.completedChapters) || 0,
          chapterCount: Number(item.chapterCount) || 0,
          courseEarnedXp: Math.max(0, Math.floor(Number(item.courseEarnedXp) || 0)),
          studyUpdatedAt: item.studyUpdatedAt || item.submittedAt || null,
          _ts: itemTs,
        });
      } else if (itemTs > existing._ts) {
        existing.studyUpdatedAt = item.studyUpdatedAt || item.submittedAt || existing.studyUpdatedAt;
        existing._ts = itemTs;
      }
    }
    for (const entry of seenCourses.values()) {
      delete entry._ts;
      entries.push(entry);
    }
  }
  return entries;
}

function matchEntry(entry, rawFilters) {
  const filters = normalizeFilters(rawFilters);
  if (filters.courseIds.length > 0 && !filters.courseIds.includes(entry.courseId)) return false;
  if (filters.studyStages.length > 0 && !filters.studyStages.includes(entry.studyStage)) return false;
  if (filters.xpFilter !== 'all') {
    const unfilteredScope = filters.courseIds.length === 0 && filters.studyStages.length === 0;
    const earned = (filters.viewMode === 'summary' && unfilteredScope
      ? (entry.learner.totalEarnedXp || entry.courseEarnedXp || 0)
      : (entry.courseEarnedXp || 0)) > 0;
    if (filters.xpFilter === 'earned' && !earned) return false;
    if (filters.xpFilter === 'none' && earned) return false;
  }
  return true;
}

function sortEntries(entries) {
  const stageRank = { completed: 0, pending_review: 1, learning: 2, not_started: 3 };
  return [...entries].sort((a, b) => {
    const ra = stageRank[a.studyStage] ?? 9;
    const rb = stageRank[b.studyStage] ?? 9;
    if (ra !== rb) return ra - rb;
    if ((b.percent || 0) !== (a.percent || 0)) return (b.percent || 0) - (a.percent || 0);
    const byName = (a.learner.name || '').localeCompare(b.learner.name || '', 'zh-CN');
    if (byName !== 0) return byName;
    return (a.courseTitle || '').localeCompare(b.courseTitle || '', 'zh-CN');
  });
}

function renderPersonCell(learner) {
  const avatar = learner.avatar?.startsWith('https://')
    ? `<img src="${e(learner.avatar)}" alt="" width="30" height="30" referrerpolicy="no-referrer">`
    : `<span class="avatar avatar-small" aria-hidden="true">${e((learner.name || '学').slice(0, 1))}</span>`;
  const accountTag = learner.accountType === 'feishu'
    ? '<span class="ac-badge aw-roster-tag-feishu">飞书</span>'
    : '<span class="ac-badge">本地</span>';
  return `<div class="aw-roster-person">${avatar}<div><div class="aw-roster-name-line"><strong>${e(learner.name)}</strong>${accountTag}</div></div></div>`;
}

function renderDeptCell(learner) {
  const dept = learnerDepartmentText(learner);
  if (!dept) return '<span class="ac-muted">—</span>';
  return `<span>${e(dept)}</span>`;
}

function renderFeishuIdCell(learner) {
  return learner.feishuId
    ? `<code class="aw-roster-emp">${e(learner.feishuId)}</code>`
    : '<span class="ac-muted">—</span>';
}

function renderDetailTable(entries) {
  if (!entries.length) {
    return '<div class="ac-empty"><strong>没有符合当前筛选条件的学员记录</strong><p>可调整上方筛选条件或点击「重置筛选」查看全部。</p></div>';
  }
  const headings = ['学员姓名', '员工编号', '飞书号', '部门', '所属课程', '课程学习状态', '经验获取', '最近学习'];
  const rows = entries.map(entry => {
    const { learner } = entry;
    const empHtml = learner.employeeNo ? `<code class="aw-roster-emp">${e(learner.employeeNo)}</code>` : '<span class="ac-muted">—</span>';
    const courseHtml = entry.courseId
      ? `<div class="aw-roster-course"><strong>${e(entry.courseTitle)}</strong></div>`
      : `<span class="ac-muted">${e(entry.courseTitle)}</span>`;
    const statusHtml = entry.courseId
      ? `<div>
          <div class="aw-roster-progress-line">${pill(studyStageLabels[entry.studyStage] || '未学习', studyStageTones[entry.studyStage] || '')}<progress max="100" value="${entry.percent}"></progress><span>${entry.percent}%</span></div>
          <small class="ac-row-summary">学习时长 ${formatDuration(entry.studySeconds)}</small>
        </div>`
      : pill('未学习', '');
    const xpHtml = entry.courseEarnedXp > 0
      ? pill(`已获 ${entry.courseEarnedXp} XP`, 'approved')
      : '<span class="ac-muted">暂未获得</span>';
    const timeHtml = entry.studyUpdatedAt
      ? `<span>${e(formatTime(entry.studyUpdatedAt))}</span>`
      : '<span class="ac-muted">—</span>';
    return `<tr>
      <td>${renderPersonCell(learner)}</td>
      <td>${empHtml}</td>
      <td>${renderFeishuIdCell(learner)}</td>
      <td>${renderDeptCell(learner)}</td>
      <td>${courseHtml}</td>
      <td>${statusHtml}</td>
      <td>${xpHtml}</td>
      <td>${timeHtml}</td>
    </tr>`;
  }).join('');
  return `<div class="ac-table-wrap aw-roster-table-wrap"><table class="ac-table aw-table aw-roster-table"><thead><tr>${headings.map(h => `<th scope="col">${e(h)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
}

function summarizeLearners(entries) {
  const byLearner = new Map();
  for (const entry of entries) {
    const id = entry.learner.id;
    if (!byLearner.has(id)) {
      byLearner.set(id, {
        learner: entry.learner,
        entries: [],
        completed: 0,
        pendingReview: 0,
        learning: 0,
        notStarted: 0,
        studySeconds: 0,
        earnedXp: 0,
        latestTs: 0,
        latestIso: null,
      });
    }
    const group = byLearner.get(id);
    if (entry.courseId) {
      group.entries.push(entry);
      if (entry.studyStage === 'completed') group.completed++;
      else if (entry.studyStage === 'pending_review') group.pendingReview++;
      else if (entry.studyStage === 'learning') group.learning++;
      else group.notStarted++;
      group.studySeconds += entry.studySeconds || 0;
      group.earnedXp += entry.courseEarnedXp || 0;
    }
    const ts = Date.parse(entry.studyUpdatedAt || '') || 0;
    if (ts > group.latestTs) {
      group.latestTs = ts;
      group.latestIso = entry.studyUpdatedAt;
    }
  }
  return [...byLearner.values()].sort((a, b) => {
    if (b.completed !== a.completed) return b.completed - a.completed;
    if (b.learning !== a.learning) return b.learning - a.learning;
    return (a.learner.name || '').localeCompare(b.learner.name || '', 'zh-CN');
  });
}

function summaryStatusText(group, singleCourseSelected) {
  if (!group.entries.length) return '未学习';
  if (singleCourseSelected && group.entries.length === 1) {
    return studyStageLabels[group.entries[0].studyStage] || '未学习';
  }
  const parts = [];
  if (group.completed) parts.push(`已完课 ${group.completed} 门`);
  if (group.pendingReview) parts.push(`待完课审核 ${group.pendingReview} 门`);
  if (group.learning) parts.push(`学习中 ${group.learning} 门`);
  if (group.notStarted) parts.push(`未学习 ${group.notStarted} 门`);
  return parts.join(' / ') || '未学习';
}

function renderSummaryTable(entries, rawFilters) {
  if (!entries.length) {
    return '<div class="ac-empty"><strong>没有符合当前筛选条件的学员</strong><p>可调整上方筛选条件或点击「重置筛选」查看全部。</p></div>';
  }
  const filters = normalizeFilters(rawFilters);
  const summaries = summarizeLearners(entries);
  const singleCourse = filters.courseIds.length === 1;
  const unfilteredScope = filters.courseIds.length === 0 && filters.studyStages.length === 0;
  const headings = ['学员姓名', '员工编号', '飞书号', '部门', '课程学习状态', '累计学习时长', '经验获取', '最近学习'];
  const rows = summaries.map(g => {
    const { learner } = g;
    const empHtml = learner.employeeNo ? `<code class="aw-roster-emp">${e(learner.employeeNo)}</code>` : '<span class="ac-muted">—</span>';
    const badges = [];
    if (singleCourse && g.entries.length === 1) {
      const st = g.entries[0].studyStage;
      badges.push(pill(studyStageLabels[st] || '未学习', studyStageTones[st] || ''));
    } else {
      if (g.completed) badges.push(pill(`已完课 ${g.completed}`, 'approved'));
      if (g.pendingReview) badges.push(pill(`待审核 ${g.pendingReview}`, 'pending'));
      if (g.learning) badges.push(pill(`学习中 ${g.learning}`, 'published'));
      if (g.notStarted) badges.push(pill(`未学习 ${g.notStarted}`, ''));
    }
    const statusHtml = badges.length ? `<div class="aw-roster-badges">${badges.join('')}</div>` : pill('未学习', '');
    const xpTotal = g.earnedXp || (unfilteredScope ? learner.totalEarnedXp : 0) || 0;
    const xpHtml = xpTotal > 0 ? pill(`已获 ${xpTotal} XP`, 'approved') : '<span class="ac-muted">暂未获得</span>';
    const timeHtml = g.latestIso ? `<span>${e(formatTime(g.latestIso))}</span>` : '<span class="ac-muted">—</span>';
    return `<tr>
      <td>${renderPersonCell(learner)}</td>
      <td>${empHtml}</td>
      <td>${renderFeishuIdCell(learner)}</td>
      <td>${renderDeptCell(learner)}</td>
      <td>${statusHtml}</td>
      <td><strong>${formatDuration(g.studySeconds || (unfilteredScope ? learner.totalStudySeconds : 0))}</strong></td>
      <td>${xpHtml}</td>
      <td>${timeHtml}</td>
    </tr>`;
  }).join('');
  return `<div class="ac-table-wrap aw-roster-table-wrap"><table class="ac-table aw-table aw-roster-table"><thead><tr>${headings.map(h => `<th scope="col">${e(h)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
}

function renderStatsBar(filteredEntries, totalLearnersCount) {
  const matchedLearnerIds = new Set(filteredEntries.map(entry => entry.learner.id));
  const completedCount = filteredEntries.filter(entry => entry.studyStage === 'completed').length;
  const learningCount = filteredEntries.filter(entry => entry.studyStage === 'learning' || entry.studyStage === 'pending_review').length;
  const notStartedCount = filteredEntries.filter(entry => entry.studyStage === 'not_started').length;
  const earnedEntries = filteredEntries.filter(entry => (entry.courseEarnedXp || 0) > 0);
  const totalXp = earnedEntries.reduce((sum, entry) => sum + (entry.courseEarnedXp || 0), 0);
  return `<div class="aw-roster-stat"><span>命中人数 / 总学员</span><strong>${matchedLearnerIds.size} <small>/ ${totalLearnersCount} 人</small></strong></div>
    <div class="aw-roster-stat"><span>课程学习状态分布</span><strong>${completedCount} 已完课 · ${learningCount} 学习中 <small>· ${notStartedCount} 未学习</small></strong></div>
    <div class="aw-roster-stat"><span>经验获取统计</span><strong>${earnedEntries.length} 人次已获经验 <small>· 共 ${totalXp} XP</small></strong></div>
    <div class="aw-roster-stat"><span>当前匹配记录</span><strong>${filteredEntries.length} <small>条课程记录</small></strong></div>`;
}

function escapeCsvCell(raw) {
  let text = String(raw ?? '').replace(/\r?\n/g, ' ').trim();
  if (/^[=+\-@\t\r]/.test(text)) {
    text = `'${text}`;
  }
  return `"${text.replace(/"/g, '""')}"`;
}

export function buildRosterCsv(entries, rawFilters, totalCourseCount = 1) {
  const filters = normalizeFilters(rawFilters);
  const header = ['姓名', '员工编号', '飞书号', '部门', '课程学习状态'].map(escapeCsvCell).join(',');
  const singleCourse = filters.courseIds.length === 1 || (filters.courseIds.length === 0 && totalCourseCount <= 1);
  const lines = [header];

  if (filters.viewMode === 'summary') {
    for (const group of summarizeLearners(entries)) {
      const { learner } = group;
      lines.push([
        learner.name || '',
        learner.employeeNo || '',
        learner.feishuId || '',
        learnerDepartmentText(learner),
        summaryStatusText(group, singleCourse),
      ].map(escapeCsvCell).join(','));
    }
  } else {
    for (const entry of sortEntries(entries)) {
      const { learner } = entry;
      const stage = studyStageLabels[entry.studyStage] || '未学习';
      const statusValue = !singleCourse && entry.courseId
        ? `${entry.courseTitle}（${stage}）`
        : stage;
      lines.push([
        learner.name || '',
        learner.employeeNo || '',
        learner.feishuId || '',
        learnerDepartmentText(learner),
        statusValue,
      ].map(escapeCsvCell).join(','));
    }
  }
  return '\uFEFF' + lines.join('\r\n');
}

function triggerCsvDownload(csvContent, courseLabel, container) {
  if (typeof Blob === 'undefined' || typeof URL === 'undefined' || typeof document === 'undefined') return;
  const safeCourse = String(courseLabel || '全部课程').replace(/[\\/:*?"<>|\u0000-\u001f]+/g, '_').trim().slice(0, 50) || '全部课程';
  const datePart = new Date().toISOString().slice(0, 10);
  const filename = `学员名单-${safeCourse}-${datePart}.csv`;
  const blob = new Blob([csvContent], { type: 'text/csv;charset=utf-8;' });
  const objectUrl = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = objectUrl;
  anchor.download = filename;
  const host = container || document.body;
  host.appendChild(anchor);
  try {
    anchor.click();
  } finally {
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 30000);
  }
}

function renderMultiDropdown(groupName, titleLabel, allLabel, options) {
  const optionItems = options.map(([val, label]) =>
    `<label class="aw-roster-multi-option"><input type="checkbox" name="${e(groupName)}" value="${e(val)}"><span>${e(label)}</span></label>`
  ).join('');
  return `<div class="aw-roster-filter">
    <span>${e(titleLabel)}</span>
    <details class="aw-roster-multi" data-roster-multi="${e(groupName)}">
      <summary class="aw-roster-multi-trigger" aria-label="筛选${e(titleLabel)}">
        <span class="aw-roster-multi-label" data-multi-label="${e(groupName)}" title="${e(allLabel)}">${e(allLabel)}</span>
      </summary>
      <div class="aw-roster-multi-menu" role="group" aria-label="${e(titleLabel)}多选列表">
        <label class="aw-roster-multi-option is-all"><input type="checkbox" data-multi-all="${e(groupName)}" checked><span>${e(allLabel)}</span></label>
        ${optionItems || '<div class="aw-roster-multi-empty">暂无可选项</div>'}
      </div>
    </details>
  </div>`;
}

export function learnerRoster(data) {
  const learners = normalizeRosterLearners(data);
  if (!learners.length) {
    return `<h2>学员名单</h2><div class="ac-modal-body"><div class="ac-empty"><strong>暂无学员</strong></div></div>`;
  }
  const allEntries = expandCourseEntries(learners);
  const courses = new Map();
  for (const c of data?.progressCourses || []) {
    if (c?.id && c?.title) courses.set(c.id, c.title);
  }
  for (const entry of allEntries) {
    if (entry.courseId && entry.courseTitle) courses.set(entry.courseId, entry.courseTitle);
  }

  const courseOptions = [...courses.entries()];
  const stageOptions = studyStageOrder.map(stage => [stage, studyStageLabels[stage]]);

  return `<div class="aw-roster-heading"><h2>学员名单</h2><p class="ac-muted">支持多选所属课程与课程学习状态，配合经验获取、展示维度筛选并一键导出名单。</p></div>
  <div class="ac-modal-body aw-roster-body" data-roster-root>
    <div class="aw-roster-stats" data-roster-stats>${renderStatsBar(allEntries, learners.length)}</div>
    <form class="aw-roster-filters" data-roster-filters>
      ${renderMultiDropdown('courseId', '所属课程', '全部课程', courseOptions)}
      ${renderMultiDropdown('studyStage', '课程学习状态', '全部学习状态', stageOptions)}
      <label class="aw-roster-filter"><span>经验获取</span>
        <select name="xpFilter" aria-label="筛选经验获取">
          ${optionHtml('all', '全部经验状态', 'all')}
          ${optionHtml('earned', '已获得课程经验')}
          ${optionHtml('none', '暂未获得经验')}
        </select></label>
      <label class="aw-roster-filter"><span>展示维度</span>
        <select name="viewMode" aria-label="展示维度">
          ${optionHtml('detail', '按课程学习明细', 'detail')}
          ${optionHtml('summary', '按学员汇总（一人一行）')}
        </select></label>
      <div class="aw-roster-actions-bar">
        <input type="reset" class="ac-btn ac-btn-secondary aw-roster-reset" value="重置筛选">
        <input type="button" class="ac-btn ac-btn-primary aw-roster-export" data-roster-export value="导出学员名单">
      </div>
    </form>
    <div data-roster-results>${renderDetailTable(sortEntries(allEntries))}</div>
  </div>`;
}

export function bindLearnerRoster(modal, data) {
  if (!modal) return;
  modal.classList.add('aw-roster-modal');
  const form = modal.querySelector('[data-roster-filters]');
  const statsNode = modal.querySelector('[data-roster-stats]');
  const resultsNode = modal.querySelector('[data-roster-results]');
  if (!form || !statsNode || !resultsNode) return;

  const learners = normalizeRosterLearners(data);
  const allEntries = expandCourseEntries(learners);
  const courses = new Map();
  for (const c of data?.progressCourses || []) {
    if (c?.id && c?.title) courses.set(c.id, c.title);
  }
  for (const entry of allEntries) {
    if (entry.courseId && entry.courseTitle) courses.set(entry.courseId, entry.courseTitle);
  }

  function readMultiValues(groupName) {
    if (typeof form.querySelectorAll === 'function') {
      const boxes = [...form.querySelectorAll(`input[name="${groupName}"]`)];
      if (boxes.length) {
        return boxes.filter(box => box.checked).map(box => String(box.value || '').trim()).filter(Boolean);
      }
    }
    const control = form.elements?.namedItem?.(groupName);
    if (!control) return [];
    if (Array.isArray(control.values)) {
      return control.values.map(v => String(v || '').trim()).filter(v => v && v !== 'all');
    }
    if (typeof control.value === 'string' && control.value.trim() && control.value.trim() !== 'all') {
      return [control.value.trim()];
    }
    return [];
  }

  function syncMultiGroup(groupName, changedTarget = null) {
    if (typeof form.querySelector !== 'function' || typeof form.querySelectorAll !== 'function') return;
    const allBox = form.querySelector(`[data-multi-all="${groupName}"]`);
    const itemBoxes = [...form.querySelectorAll(`input[name="${groupName}"]`)];
    if (allBox && itemBoxes.length) {
      if (changedTarget === allBox) {
        allBox.checked = true;
        for (const box of itemBoxes) box.checked = false;
      } else {
        const checkedCount = itemBoxes.filter(box => box.checked).length;
        allBox.checked = checkedCount === 0;
      }
    }
    const selected = readMultiValues(groupName);
    const labelNode = form.querySelector(`[data-multi-label="${groupName}"]`);
    if (labelNode) {
      const summary = formatMultiSummary(groupName, selected, courses);
      labelNode.textContent = summary.text;
      labelNode.title = summary.title;
    }
  }

  function readFilters() {
    const xpControl = form.elements?.namedItem?.('xpFilter');
    const viewControl = form.elements?.namedItem?.('viewMode');
    return normalizeFilters({
      courseIds: readMultiValues('courseId'),
      studyStages: readMultiValues('studyStage'),
      xpFilter: xpControl && typeof xpControl.value === 'string' ? xpControl.value.trim() : 'all',
      viewMode: viewControl && typeof viewControl.value === 'string' ? viewControl.value.trim() : 'detail',
    });
  }

  function matchedEntries(filters) {
    return allEntries.filter(entry => matchEntry(entry, filters));
  }

  function update(event) {
    const target = event?.target || null;
    if (target) {
      const allGroup = target.getAttribute?.('data-multi-all');
      if (allGroup) {
        syncMultiGroup(allGroup, target);
      } else if (target.name === 'courseId' || target.name === 'studyStage') {
        syncMultiGroup(target.name, target);
      }
    } else {
      syncMultiGroup('courseId');
      syncMultiGroup('studyStage');
    }
    const filters = readFilters();
    const matched = matchedEntries(filters);
    statsNode.innerHTML = renderStatsBar(matched, learners.length);
    resultsNode.innerHTML = filters.viewMode === 'summary'
      ? renderSummaryTable(matched, filters)
      : renderDetailTable(sortEntries(matched));
  }

  if (typeof form.querySelectorAll === 'function') {
    const multiDropdowns = [...form.querySelectorAll('[data-roster-multi]')];
    for (const details of multiDropdowns) {
      details.addEventListener?.('toggle', () => {
        if (!details.open) return;
        for (const other of multiDropdowns) {
          if (other !== details && other.open) other.open = false;
        }
      });
    }
    modal.addEventListener?.('click', event => {
      for (const details of multiDropdowns) {
        if (details.open && typeof details.contains === 'function' && !details.contains(event.target)) {
          details.open = false;
        }
      }
    });
  }

  const exportControl = modal.querySelector('[data-roster-export]');
  if (exportControl) {
    exportControl.addEventListener('click', () => {
      const filters = readFilters();
      const matched = matchedEntries(filters);
      const csv = buildRosterCsv(matched, filters, courses.size);
      const courseLabel = filters.courseIds.length === 0
        ? '全部课程'
        : filters.courseIds.length === 1
          ? (courses.get(filters.courseIds[0]) || '筛选课程')
          : `已选${filters.courseIds.length}门课程`;
      triggerCsvDownload(csv, courseLabel, modal);
    });
  }

  form.addEventListener('submit', event => { event.preventDefault(); update(); });
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  form.addEventListener('reset', () => {
    if (typeof form.querySelectorAll === 'function') {
      for (const details of form.querySelectorAll('[data-roster-multi]')) {
        details.open = false;
      }
    }
    setTimeout(() => update(), 0);
  });
}
