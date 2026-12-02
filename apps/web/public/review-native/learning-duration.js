// Published editions store minutes. Four decimal places in hours also preserve
// the historical share form's tenth-of-a-minute precision on a round trip.
export function hoursFromMinutes(minutes) {
  if (minutes === '' || minutes == null) return '';
  const value = Number(minutes);
  return Number.isFinite(value) ? Number((value / 60).toFixed(4)) : '';
}

export function minutesFromHours(hours, precision = 0) {
  if (hours === '' || hours == null) return NaN;
  return Number((Number(hours) * 60).toFixed(precision));
}

export function estimatedTime(minutes) {
  const hours = hoursFromMinutes(minutes);
  return hours === '' ? '—' : hours + ' 小时';
}
