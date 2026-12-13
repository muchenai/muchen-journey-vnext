import { escapeHtml as e } from './core.js?v=20261213-novice-completion';

const studyStageLabels = {
  completed: '已完课',
  pending_review: '待完课审核',
  learning: '学习中',
  not_started: '未学习',
};

const studyStageTones = {
  completed: 'approved',
  pending_review: 'pending',
  learning: 'published',
  not_started: '',
};

const gradeTones = {
  passed: 'approved',
  failed: 'rejected',
  pending: 'pending',
  unsubmitted: '',
  no_exam: '',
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

export function normalizeRosterLearners(data) {
  if (Array.isArray(data?.learnerRosterDetails) && data.learnerRosterDetails.length) {
    return data.learnerRosterDetails;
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
        workKey: `course:${r.courseId || ''}`,
        workKind: 'no_exam',
        chapterTitle: '',
        workTitle: '无课后作业',
        prompt: '',
        gradeStatus: 'no_exam',
        resultLabel: '免测验',
        score: null,
        correctCount: null,
        attemptCount: 0,
        answerText: '',
        answerLinks: [],
        answerFiles: [],
        feedback: '',
        submittedAt: null,
      };
    });
    return {
      id: person.id,
      name: profile.name || person.name || '未命名学员',
      accountName: person.name || '',
      employeeNo: profile.employeeNo || '',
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

function expandDetailEntries(learners) {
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
        workKind: 'none',
        chapterTitle: '',
        workTitle: '暂无做题记录',
        prompt: '',
        gradeStatus: 'unsubmitted',
        resultLabel: '未作答',
        score: null,
        correctCount: null,
        attemptCount: 0,
        answerText: '',
        answerLinks: [],
        answerFiles: [],
        feedback: '',
        submittedAt: null,
      });
      continue;
    }
    for (const item of learner.items) {
      entries.push({ learner, ...item });
    }
  }
  return entries;
}

function matchScoreBand(score, band) {
  if (band === 'all') return true;
  const has = typeof score === 'number' && Number.isFinite(score);
  if (band === 'has_score') return has;
  if (band === 'no_score') return !has;
  if (!has) return false;
  if (band === '90_plus') return score >= 90;
  if (band === '80_89') return score >= 80 && score < 90;
  if (band === '60_79') return score >= 60 && score < 80;
  if (band === 'under_60') return score < 60;
  return true;
}

function matchEntry(entry, filters) {
  const { learner } = entry;
  if (filters.department !== 'all') {
    const depts = learner.departments?.length ? learner.departments : learner.departmentPaths || [];
    if (filters.department === 'unassigned') {
      if (depts.length) return false;
    } else if (!depts.some(d => d === filters.department || d.split('/').map(s => s.trim()).includes(filters.department))) {
      return false;
    }
  }
  if (filters.jobTitle !== 'all') {
    if (filters.jobTitle === 'unassigned') {
      if (learner.jobTitle) return false;
    } else if (learner.jobTitle !== filters.jobTitle) {
      return false;
    }
  }
  if (filters.accountFilter !== 'all') {
    if (filters.accountFilter === 'feishu_emp' && !(learner.accountType === 'feishu' && learner.employeeNo)) return false;
    if (filters.accountFilter === 'feishu' && learner.accountType !== 'feishu') return false;
    if (filters.accountFilter === 'trial' && learner.accountType !== 'trial') return false;
    if (filters.accountFilter === 'no_emp' && Boolean(learner.employeeNo)) return false;
  }
  if (filters.xpFilter !== 'all') {
    const earned = (entry.courseEarnedXp || learner.totalEarnedXp || 0) > 0;
    if (filters.xpFilter === 'earned' && !earned) return false;
    if (filters.xpFilter === 'none' && earned) return false;
  }
  if (filters.courseId !== 'all' && entry.courseId !== filters.courseId) return false;
  if (filters.studyStage !== 'all' && entry.studyStage !== filters.studyStage) return false;
  if (filters.workTitle !== 'all') {
    if (filters.workTitle === 'has_work') {
      if (entry.workKind === 'no_exam' || entry.workKind === 'none') return false;
    } else if (filters.workTitle === 'no_exam') {
      if (entry.workKind !== 'no_exam' && entry.workKind !== 'none') return false;
    } else if (entry.workTitle !== filters.workTitle) {
      return false;
    }
  }
  if (filters.grade !== 'all') {
    if (filters.grade === 'answered') {
      if (!['passed', 'failed', 'pending'].includes(entry.gradeStatus)) return false;
    } else if (entry.gradeStatus !== filters.grade) {
      return false;
    }
  }
  if (!matchScoreBand(entry.score, filters.scoreBand)) return false;
  if (filters.q) {
    const haystack = [
      learner.name,
      learner.accountName,
      learner.employeeNo,
      learner.jobTitle,
      ...(learner.departmentPaths || []),
      ...(learner.departments || []),
      entry.courseTitle,
      entry.chapterTitle,
      entry.workTitle,
      entry.prompt,
      entry.answerText,
      entry.feedback,
      entry.resultLabel,
      entry.score != null ? `${entry.score}分` : '',
    ].filter(Boolean).join(' ').toLowerCase();
    const terms = filters.q.toLowerCase().split(/\s+/).filter(Boolean);
    if (!terms.every(term => haystack.includes(term))) return false;
  }
  return true;
}

function compareNullableNumbers(a, b, desc = true) {
  const aHas = typeof a === 'number' && Number.isFinite(a);
  const bHas = typeof b === 'number' && Number.isFinite(b);
  if (aHas !== bHas) return aHas ? -1 : 1;
  if (!aHas) return 0;
  return desc ? b - a : a - b;
}

function sortEntries(entries, sortBy) {
  const copy = [...entries];
  copy.sort((a, b) => {
    if (sortBy === 'score_desc') {
      const diff = compareNullableNumbers(a.score, b.score, true);
      if (diff) return diff;
    } else if (sortBy === 'score_asc') {
      const diff = compareNullableNumbers(a.score, b.score, false);
      if (diff) return diff;
    } else if (sortBy === 'time_desc') {
      const ta = Date.parse(a.submittedAt || a.studyUpdatedAt || '') || 0;
      const tb = Date.parse(b.submittedAt || b.studyUpdatedAt || '') || 0;
      if (tb !== ta) return tb - ta;
    } else if (sortBy === 'progress_desc') {
      if ((b.percent || 0) !== (a.percent || 0)) return (b.percent || 0) - (a.percent || 0);
    } else if (sortBy === 'duration_desc') {
      if ((b.studySeconds || 0) !== (a.studySeconds || 0)) return (b.studySeconds || 0) - (a.studySeconds || 0);
    } else if (sortBy === 'emp_asc') {
      const ea = a.learner.employeeNo || '\uffff';
      const eb = b.learner.employeeNo || '\uffff';
      const cmp = ea.localeCompare(eb, 'zh-CN', { numeric: true });
      if (cmp) return cmp;
    }
    return (a.learner.name || '').localeCompare(b.learner.name || '', 'zh-CN');
  });
  return copy;
}

function renderPersonCell(learner) {
  const avatar = learner.avatar?.startsWith('https://')
    ? `<img src="${e(learner.avatar)}" alt="" width="30" height="30" referrerpolicy="no-referrer">`
    : `<span class="avatar avatar-small" aria-hidden="true">${e((learner.name || '学').slice(0, 1))}</span>`;
  const accountTag = learner.accountType === 'feishu'
    ? '<span class="ac-badge aw-roster-tag-feishu">飞书</span>'
    : '<span class="ac-badge">本地</span>';
  const alias = learner.accountName && learner.accountName !== learner.name
    ? `<small class="ac-row-summary">账号：${e(learner.accountName)}</small>`
    : '';
  return `<div class="aw-roster-person">${avatar}<div><div class="aw-roster-name-line"><strong>${e(learner.name)}</strong>${accountTag}</div>${alias}</div></div>`;
}

function renderDeptJobCell(learner) {
  const dept = (learner.departmentPaths?.length ? learner.departmentPaths : learner.departments || []).join('；');
  const job = learner.jobTitle || '';
  if (!dept && !job) return '<span class="ac-muted">—</span>';
  return `<div>${dept ? `<span>${e(dept)}</span>` : '<span class="ac-muted">未分配部门</span>'}${job ? `<small class="ac-row-summary">${e(job)}</small>` : ''}</div>`;
}

function renderWorkDetail(entry) {
  if (entry.workKind === 'no_exam' || entry.workKind === 'none') {
    return `<span class="ac-muted">${e(entry.workTitle)}</span>`;
  }
  const kindLabel = entry.workKind === 'independent' ? '独立布置' : '章节作业';
  const metaParts = [entry.chapterTitle, kindLabel];
  if (entry.attemptCount > 1) metaParts.push(`已提交 ${entry.attemptCount} 次`);
  const extraLines = [];
  if (entry.prompt && entry.prompt !== entry.workTitle) {
    extraLines.push(`<p><strong>题目要求：</strong>${e(entry.prompt)}</p>`);
  }
  if (entry.answerText && entry.answerText !== entry.resultLabel) {
    extraLines.push(`<p class="aw-preserve"><strong>作答内容：</strong>${e(entry.answerText)}</p>`);
  }
  if (entry.answerLinks?.length) {
    extraLines.push(`<p><strong>提交链接：</strong>${entry.answerLinks.filter(u => /^https?:\/\//i.test(u)).map(u => `<a href="${e(u)}" target="_blank" rel="noopener noreferrer">${e(u)}</a>`).join(' 、 ')}</p>`);
  }
  if (entry.answerFiles?.length) {
    extraLines.push(`<p><strong>提交附件：</strong>${entry.answerFiles.map(e).join('、')}</p>`);
  }
  if (entry.feedback) {
    extraLines.push(`<p><strong>审核评语：</strong>${e(entry.feedback)}</p>`);
  }
  const detailsHtml = extraLines.length
    ? `<details class="aw-roster-details"><summary>查看做题详情</summary><div class="aw-roster-details-body">${extraLines.join('')}</div></details>`
    : '';
  return `<div class="aw-roster-work"><strong>${e(entry.workTitle)}</strong><small class="ac-row-summary">${e(metaParts.filter(Boolean).join(' · '))}</small>${detailsHtml}</div>`;
}

function renderDetailTable(entries) {
  if (!entries.length) {
    return '<div class="ac-empty"><strong>没有符合当前筛选条件的学员或做题记录</strong><p>可调整上方筛选条件或点击「重置筛选」查看全部。</p></div>';
  }
  const headings = ['学员姓名', '员工编号', '部门 / 职务', '所属课程 & 进度', '做题内容', '分数', '及格情况', '提交 / 最近学习'];
  const rows = entries.map(entry => {
    const { learner } = entry;
    const empHtml = learner.employeeNo ? `<code class="aw-roster-emp">${e(learner.employeeNo)}</code>` : '<span class="ac-muted">—</span>';
    const courseHtml = entry.courseId
      ? `<div class="aw-roster-course"><strong>${e(entry.courseTitle)}</strong>
          <div class="aw-roster-progress-line"><progress max="100" value="${entry.percent}"></progress><span>${entry.percent}%</span>${pill(studyStageLabels[entry.studyStage] || '未学习', studyStageTones[entry.studyStage] || '')}</div>
          <small class="ac-row-summary">时长 ${formatDuration(entry.studySeconds)}${entry.courseEarnedXp > 0 ? ` · 已获 ${entry.courseEarnedXp} XP` : ''}</small></div>`
      : `<span class="ac-muted">${e(entry.courseTitle)}</span>`;
    const hasScore = typeof entry.score === 'number' && Number.isFinite(entry.score);
    const scoreHtml = hasScore
      ? `<div class="aw-roster-score"><strong class="${entry.gradeStatus === 'failed' ? 'is-fail' : 'is-pass'}">${e(String(entry.score))} 分</strong>${entry.correctCount != null ? `<small class="ac-row-summary">答对 ${e(String(entry.correctCount))} 题</small>` : ''}</div>`
      : '<span class="ac-muted">—</span>';
    const gradeHtml = pill(entry.resultLabel || '未作答', gradeTones[entry.gradeStatus] || '');
    const timeHtml = entry.submittedAt
      ? `<div><span>${e(formatTime(entry.submittedAt))}</span><small class="ac-row-summary">交卷/提交</small></div>`
      : entry.studyUpdatedAt
        ? `<div><span>${e(formatTime(entry.studyUpdatedAt))}</span><small class="ac-row-summary">最近学习</small></div>`
        : '<span class="ac-muted">—</span>';
    return `<tr>
      <td>${renderPersonCell(learner)}</td>
      <td>${empHtml}</td>
      <td>${renderDeptJobCell(learner)}</td>
      <td>${courseHtml}</td>
      <td>${renderWorkDetail(entry)}</td>
      <td>${scoreHtml}</td>
      <td>${gradeHtml}</td>
      <td>${timeHtml}</td>
    </tr>`;
  }).join('');
  return `<div class="ac-table-wrap aw-roster-table-wrap"><table class="ac-table aw-table aw-roster-table"><thead><tr>${headings.map(h => `<th scope="col">${e(h)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
}

function renderSummaryTable(entries, sortBy) {
  if (!entries.length) {
    return '<div class="ac-empty"><strong>没有符合当前筛选条件的学员</strong><p>可调整上方筛选条件或点击「重置筛选」查看全部。</p></div>';
  }
  const byLearner = new Map();
  for (const entry of entries) {
    const id = entry.learner.id;
    if (!byLearner.has(id)) {
      byLearner.set(id, {
        learner: entry.learner,
        workItems: [],
        scores: [],
        passed: 0,
        failed: 0,
        pending: 0,
        unsubmitted: 0,
        latestTs: 0,
        latestIso: null,
      });
    }
    const group = byLearner.get(id);
    if (entry.workKind !== 'no_exam' && entry.workKind !== 'none') {
      group.workItems.push(entry);
      if (entry.gradeStatus === 'passed') group.passed++;
      else if (entry.gradeStatus === 'failed') group.failed++;
      else if (entry.gradeStatus === 'pending') group.pending++;
      else group.unsubmitted++;
      if (typeof entry.score === 'number' && Number.isFinite(entry.score)) group.scores.push(entry.score);
    }
    const ts = Date.parse(entry.submittedAt || entry.studyUpdatedAt || '') || 0;
    if (ts > group.latestTs) {
      group.latestTs = ts;
      group.latestIso = entry.submittedAt || entry.studyUpdatedAt;
    }
  }
  const summaries = [...byLearner.values()].map(group => {
    const avgScore = group.scores.length
      ? Math.round((group.scores.reduce((a, b) => a + b, 0) / group.scores.length) * 10) / 10
      : null;
    const maxScore = group.scores.length ? Math.max(...group.scores) : null;
    const avgPercent = group.learner.totalCourses
      ? Math.round((group.learner.completedCourses / group.learner.totalCourses) * 100)
      : 0;
    return { ...group, avgScore, maxScore, avgPercent };
  });
  summaries.sort((a, b) => {
    if (sortBy === 'score_desc') {
      const diff = compareNullableNumbers(a.avgScore, b.avgScore, true);
      if (diff) return diff;
    } else if (sortBy === 'score_asc') {
      const diff = compareNullableNumbers(a.avgScore, b.avgScore, false);
      if (diff) return diff;
    } else if (sortBy === 'time_desc' && b.latestTs !== a.latestTs) {
      return b.latestTs - a.latestTs;
    } else if (sortBy === 'progress_desc' && b.avgPercent !== a.avgPercent) {
      return b.avgPercent - a.avgPercent;
    } else if (sortBy === 'duration_desc' && (b.learner.totalStudySeconds || 0) !== (a.learner.totalStudySeconds || 0)) {
      return (b.learner.totalStudySeconds || 0) - (a.learner.totalStudySeconds || 0);
    } else if (sortBy === 'emp_asc') {
      const ea = a.learner.employeeNo || '\uffff';
      const eb = b.learner.employeeNo || '\uffff';
      const cmp = ea.localeCompare(eb, 'zh-CN', { numeric: true });
      if (cmp) return cmp;
    }
    return (a.learner.name || '').localeCompare(b.learner.name || '', 'zh-CN');
  });

  const headings = ['学员姓名', '员工编号', '部门 / 职务', '完课进度', '做题概况', '平均分 / 最高分', '及格情况汇总', '累计时长 & 经验'];
  const rows = summaries.map(g => {
    const { learner } = g;
    const empHtml = learner.employeeNo ? `<code class="aw-roster-emp">${e(learner.employeeNo)}</code>` : '<span class="ac-muted">—</span>';
    const courseHtml = learner.totalCourses
      ? `<div><strong>${learner.completedCourses} / ${learner.totalCourses} 门已完课</strong><small class="ac-row-summary">已开始 ${learner.startedCourses} 门</small></div>`
      : '<span class="ac-muted">暂无课程</span>';
    const titles = [...new Set(g.workItems.filter(w => w.gradeStatus !== 'unsubmitted').map(w => w.workTitle))];
    const workSummary = g.workItems.length
      ? `<div><strong>已答 ${g.passed + g.failed + g.pending} / ${g.workItems.length} 题</strong>${titles.length ? `<small class="ac-row-summary">${e(titles.slice(0, 2).join('、'))}${titles.length > 2 ? ` 等 ${titles.length} 项` : ''}</small>` : '<small class="ac-row-summary">暂未交卷</small>'}</div>`
      : '<span class="ac-muted">无测验</span>';
    const scoreHtml = g.avgScore != null
      ? `<div class="aw-roster-score"><strong>均分 ${e(String(g.avgScore))}</strong><small class="ac-row-summary">最高 ${e(String(g.maxScore))} 分</small></div>`
      : '<span class="ac-muted">—</span>';
    const badges = [];
    if (g.passed) badges.push(pill(`及格 ${g.passed}`, 'approved'));
    if (g.failed) badges.push(pill(`不及格 ${g.failed}`, 'rejected'));
    if (g.pending) badges.push(pill(`待审 ${g.pending}`, 'pending'));
    if (g.unsubmitted) badges.push(pill(`未答 ${g.unsubmitted}`, ''));
    const gradeHtml = badges.length ? `<div class="aw-roster-badges">${badges.join('')}</div>` : '<span class="ac-muted">—</span>';
    const timeXpHtml = `<div><strong>${formatDuration(learner.totalStudySeconds)}</strong><small class="ac-row-summary">${learner.totalEarnedXp > 0 ? `累计 ${learner.totalEarnedXp} XP · ` : ''}${g.latestIso ? formatTime(g.latestIso) : '暂无学习记录'}</small></div>`;
    return `<tr>
      <td>${renderPersonCell(learner)}</td>
      <td>${empHtml}</td>
      <td>${renderDeptJobCell(learner)}</td>
      <td>${courseHtml}</td>
      <td>${workSummary}</td>
      <td>${scoreHtml}</td>
      <td>${gradeHtml}</td>
      <td>${timeXpHtml}</td>
    </tr>`;
  }).join('');
  return `<div class="ac-table-wrap aw-roster-table-wrap"><table class="ac-table aw-table aw-roster-table"><thead><tr>${headings.map(h => `<th scope="col">${e(h)}</th>`).join('')}</tr></thead><tbody>${rows}</tbody></table></div>`;
}

function renderStatsBar(filteredEntries, totalLearnersCount) {
  const matchedLearnerIds = new Set(filteredEntries.map(entry => entry.learner.id));
  const examEntries = filteredEntries.filter(entry => entry.workKind !== 'no_exam' && entry.workKind !== 'none');
  const passedCount = examEntries.filter(entry => entry.gradeStatus === 'passed').length;
  const failedCount = examEntries.filter(entry => entry.gradeStatus === 'failed').length;
  const pendingCount = examEntries.filter(entry => entry.gradeStatus === 'pending').length;
  const gradedTotal = passedCount + failedCount;
  const passRate = gradedTotal ? `${Math.round((passedCount / gradedTotal) * 100)}%` : '—';
  const scores = examEntries.map(entry => entry.score).filter(s => typeof s === 'number' && Number.isFinite(s));
  const avgScore = scores.length ? `${Math.round((scores.reduce((a, b) => a + b, 0) / scores.length) * 10) / 10} 分` : '—';
  const maxScore = scores.length ? `${Math.max(...scores)} 分` : '—';
  return `<div class="aw-roster-stat"><span>命中人数 / 总学员</span><strong>${matchedLearnerIds.size} <small>/ ${totalLearnersCount} 人</small></strong></div>
    <div class="aw-roster-stat"><span>做题及格 / 不及格</span><strong>${passedCount} 及格 · ${failedCount} 不及格 <small>${pendingCount ? `· ${pendingCount} 待审` : `· 及格率 ${passRate}`}</small></strong></div>
    <div class="aw-roster-stat"><span>分数统计（有分项）</span><strong>均分 ${avgScore} <small>· 最高 ${maxScore}</small></strong></div>
    <div class="aw-roster-stat"><span>当前匹配记录</span><strong>${filteredEntries.length} <small>条明细</small></strong></div>`;
}

const defaultFilters = () => ({
  q: '',
  viewMode: 'detail',
  grade: 'all',
  scoreBand: 'all',
  workTitle: 'all',
  courseId: 'all',
  department: 'all',
  jobTitle: 'all',
  studyStage: 'all',
  accountFilter: 'all',
  xpFilter: 'all',
  sortBy: 'default',
});

export function learnerRoster(data) {
  const learners = normalizeRosterLearners(data);
  if (!learners.length) {
    return `<h2>学员名单</h2><div class="ac-modal-body"><div class="ac-empty"><strong>暂无学员</strong></div></div>`;
  }
  const allEntries = expandDetailEntries(learners);
  const courses = new Map();
  const works = new Set();
  const departments = new Set();
  const jobs = new Set();
  for (const learner of learners) {
    for (const d of learner.departments || []) if (d) departments.add(d);
    if (!learner.departments?.length) {
      for (const dp of learner.departmentPaths || []) {
        const leaf = dp.split('/').map(s => s.trim()).filter(Boolean).at(-1);
        if (leaf) departments.add(leaf);
      }
    }
    if (learner.jobTitle) jobs.add(learner.jobTitle);
  }
  for (const entry of allEntries) {
    if (entry.courseId && entry.courseTitle) courses.set(entry.courseId, entry.courseTitle);
    if (entry.workKind !== 'no_exam' && entry.workKind !== 'none' && entry.workTitle) works.add(entry.workTitle);
  }

  return `<div class="aw-roster-heading"><h2>学员名单</h2><p class="ac-muted">支持按姓名、员工编号、部门、职务、课程、做题内容、分数段、及格状态、学习进度与账号类型多维组合筛选。</p></div>
  <div class="ac-modal-body aw-roster-body" data-roster-root>
    <div class="aw-roster-stats" data-roster-stats>${renderStatsBar(allEntries, learners.length)}</div>
    <form class="aw-roster-filters" data-roster-filters>
      <label class="aw-roster-filter aw-roster-search-field"><span>关键词搜索</span>
        <input type="search" name="q" autocomplete="off" aria-label="搜索学员或做题记录" placeholder="搜索姓名、员工编号、部门、职务、课程或做题内容…"></label>
      <label class="aw-roster-filter"><span>展示维度</span>
        <select name="viewMode" aria-label="展示维度">
          ${optionHtml('detail', '按做题与课程明细', 'detail')}
          ${optionHtml('summary', '按学员汇总（一人一行）')}
        </select></label>
      <label class="aw-roster-filter"><span>及格情况</span>
        <select name="grade" aria-label="筛选及格情况">
          ${optionHtml('all', '全部及格情况', 'all')}
          ${optionHtml('passed', '及格 / 已通过')}
          ${optionHtml('failed', '不及格 / 待修改')}
          ${optionHtml('pending', '待审核 / 同步中')}
          ${optionHtml('unsubmitted', '未作答')}
          ${optionHtml('answered', '全部已作答')}
        </select></label>
      <label class="aw-roster-filter"><span>分数区间</span>
        <select name="scoreBand" aria-label="筛选分数区间">
          ${optionHtml('all', '全部分数区间', 'all')}
          ${optionHtml('90_plus', '90 分及以上（优秀）')}
          ${optionHtml('80_89', '80 - 89 分（良好）')}
          ${optionHtml('60_79', '60 - 79 分（及格段）')}
          ${optionHtml('under_60', '60 分以下（低分段）')}
          ${optionHtml('has_score', '有分数记录')}
          ${optionHtml('no_score', '无分数记录')}
        </select></label>
      <label class="aw-roster-filter"><span>做题内容</span>
        <select name="workTitle" aria-label="筛选做题内容">
          ${optionHtml('all', '全部做题内容', 'all')}
          ${optionHtml('has_work', '有课后作业 / 表单考试')}
          ${optionHtml('no_exam', '无课后作业（纯学习）')}
          ${[...works].sort((a, b) => a.localeCompare(b, 'zh-CN')).map(w => optionHtml(w, w)).join('')}
        </select></label>
      <label class="aw-roster-filter"><span>所属课程</span>
        <select name="courseId" aria-label="筛选所属课程">
          ${optionHtml('all', '全部课程', 'all')}
          ${[...courses.entries()].map(([id, title]) => optionHtml(id, title)).join('')}
        </select></label>
      <label class="aw-roster-filter"><span>部门</span>
        <select name="department" aria-label="筛选部门">
          ${optionHtml('all', '全部部门', 'all')}
          ${[...departments].sort((a, b) => a.localeCompare(b, 'zh-CN')).map(d => optionHtml(d, d)).join('')}
          ${optionHtml('unassigned', '未分配部门')}
        </select></label>
      <label class="aw-roster-filter"><span>职务 / 岗位</span>
        <select name="jobTitle" aria-label="筛选职务">
          ${optionHtml('all', '全部职务', 'all')}
          ${[...jobs].sort((a, b) => a.localeCompare(b, 'zh-CN')).map(j => optionHtml(j, j)).join('')}
          ${optionHtml('unassigned', '未填写职务')}
        </select></label>
      <label class="aw-roster-filter"><span>课程学习状态</span>
        <select name="studyStage" aria-label="筛选课程学习状态">
          ${optionHtml('all', '全部学习状态', 'all')}
          ${optionHtml('completed', '已完课')}
          ${optionHtml('pending_review', '待课程完成审核')}
          ${optionHtml('learning', '学习中')}
          ${optionHtml('not_started', '未开始学习')}
        </select></label>
      <label class="aw-roster-filter"><span>账号与工号</span>
        <select name="accountFilter" aria-label="筛选账号与工号">
          ${optionHtml('all', '全部账号类型', 'all')}
          ${optionHtml('feishu_emp', '飞书账号（有工号）')}
          ${optionHtml('feishu', '飞书正式账号')}
          ${optionHtml('trial', '本地 / 试用账号')}
          ${optionHtml('no_emp', '无员工编号')}
        </select></label>
      <label class="aw-roster-filter"><span>经验获取</span>
        <select name="xpFilter" aria-label="筛选经验获取">
          ${optionHtml('all', '全部经验状态', 'all')}
          ${optionHtml('earned', '已获得课程经验')}
          ${optionHtml('none', '暂未获得经验')}
        </select></label>
      <label class="aw-roster-filter"><span>排序方式</span>
        <select name="sortBy" aria-label="选择排序方式">
          ${optionHtml('default', '默认排序（姓名）', 'default')}
          ${optionHtml('score_desc', '分数从高到低')}
          ${optionHtml('score_asc', '分数从低到高')}
          ${optionHtml('time_desc', '最近提交 / 学习时间')}
          ${optionHtml('progress_desc', '学习进度从高到低')}
          ${optionHtml('duration_desc', '学习时长从高到低')}
          ${optionHtml('emp_asc', '员工编号排序')}
        </select></label>
      <div class="aw-roster-filter aw-roster-reset-wrap">
        <input type="reset" class="ac-btn ac-btn-secondary aw-roster-reset" value="重置筛选">
      </div>
    </form>
    <div data-roster-results>${renderDetailTable(sortEntries(allEntries, 'default'))}</div>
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
  const allEntries = expandDetailEntries(learners);

  function readFilters() {
    const f = defaultFilters();
    for (const key of Object.keys(f)) {
      const control = form.elements.namedItem(key);
      if (control && typeof control.value === 'string') f[key] = control.value.trim();
    }
    return f;
  }

  function update() {
    const filters = readFilters();
    const matched = allEntries.filter(entry => matchEntry(entry, filters));
    statsNode.innerHTML = renderStatsBar(matched, learners.length);
    resultsNode.innerHTML = filters.viewMode === 'summary'
      ? renderSummaryTable(matched, filters.sortBy)
      : renderDetailTable(sortEntries(matched, filters.sortBy));
  }

  form.addEventListener('submit', event => { event.preventDefault(); update(); });
  form.addEventListener('input', update);
  form.addEventListener('change', update);
  form.addEventListener('reset', () => { setTimeout(update, 0); });
}
