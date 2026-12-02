export function learnerPortalHref(page, camp) {
  if (page === 'academy' || page === 'guild') return '/app?view=' + page;
  if (page === 'publish/village-courses') return '/app?view=village';
  if (['publish', 'review', 'library'].includes(page)) {
    if (camp === 'exploration') return '/app?view=tasks';
    if (camp === 'novice') return '/app?view=village';
  }
  return '/app?view=dashboard';
}
