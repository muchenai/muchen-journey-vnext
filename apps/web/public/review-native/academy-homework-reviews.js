export const typeLabel = type => type === 'reflection' ? '心得' : '普通作业';
export const stages = {submitted:'待作业审核', sync_pending:'等待飞书结果', returned:'待修改', awaiting_xp:'作业已通过', passed:'作业已通过'};
export const reviewAction = status => status==='submitted'?'审核作业':'查看记录';

export function standaloneReview(work, person) {
  return {
    key:JSON.stringify([work.id,person.id]), id:work.id, learnerId:person.id, learnerName:person.name,
    courseId:work.courseId, courseTitle:work.courseTitle, chapterTitle:work.chapterTitle, title:work.title, type:work.type,
    reviewerName:work.reviewerName, publisherId:work.publisherId,
    prompt:work.text, xp:work.xp, submission:person.submission,
  };
}

export function reviewEntries(data) {
  const independent = data.works.filter(work=>work.canReview!==false).flatMap(work => work.recipients.filter(person=>person.submission)
    .map(person=>standaloneReview(work,person)));
  const chapters = (data.chapterReviews || []).map(row=>({
    ...row, key:JSON.stringify([row.courseId,row.courseRevision,row.chapterId,row.assessmentId,row.learnerId]),
    title:row.prompt || (typeLabel(row.type)+' · '+row.chapterTitle),
  }));
  return independent.concat(chapters);
}

function reviewableHomework(data) {
  return [...(data.chapterReviews || []), ...data.works.filter(work=>work.canReview!==false && work.status==='published')];
}

export function reviewCourses(data) {
  const courses=new Map();
  for(const course of data.courses || [])courses.set(course.id,course.title);
  for(const row of reviewableHomework(data)) {
    if(row.courseId && !courses.has(row.courseId))courses.set(row.courseId,row.courseTitle || row.courseId);
  }
  return courses;
}

export function reviewPublishers(data) {
  const publishers=new Map();
  for(const row of reviewableHomework(data)) {
    if(row.publisherId)publishers.set(row.publisherId,row.publisherName || row.publisherId);
  }
  return publishers;
}

export function reviewRows(data, history=false, courseId='', publisherId='') {
  const entries=reviewEntries(data).filter(row=>
    (!courseId || row.courseId===courseId) && (!publisherId || row.publisherId===publisherId));
  if(!history)return entries.filter(row=>row.submission.status==='submitted');
  const reviewedAt=row=>row.submission.xpReviewedAt || row.submission.reviewedAt || row.submission.submittedAt || row.submission.time || '';
  return entries.flatMap(row=>{
    const records=(row.submission.history || []).map((submission,index)=>({
      ...row, key:JSON.stringify([row.key,'returned',index]), readOnly:true,
      submission:{...submission,status:submission.status || 'returned'},
    }));
    if(['returned','awaiting_xp','passed'].includes(row.submission.status))records.push({...row,readOnly:true});
    return records;
  }).sort((a,b)=>reviewedAt(b).localeCompare(reviewedAt(a)));
}

export function reviewCommand(entry, decision, feedback) {
  const body={learnerId:entry.learnerId,revision:entry.submission.revision,feedback};
  if(entry.id) {
    Object.assign(body,{action:'grade',id:entry.id});
  } else {
    Object.assign(body,{action:'gradeChapter',courseId:entry.courseId,
      courseRevision:entry.courseRevision,submissionId:entry.submission.id,chapterId:entry.chapterId,assessmentId:entry.assessmentId});
  }
  return {...body,decision};
}
