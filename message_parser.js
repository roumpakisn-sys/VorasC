// Read Greek scheduling messages locally. Extract labelled fields before looking
// for dates, times and quantities, so a phone or street number can't become an hour.
const WEEK = ['δευτερα', 'τριτη', 'τεταρτη', 'πεμπτη', 'παρασκευη', 'σαββατο', 'κυριακη'];
const NUMBER_WORDS = {
  ενα: 1, μια: 1, εναν: 1, δυο: 2, τρεισ: 3, τρια: 3, τεσσερισ: 4, τεσσερα: 4,
  πεντε: 5, εξι: 6, επτα: 7, εφτα: 7, οκτω: 8, οχτω: 8, εννεα: 9, εννια: 9,
  δεκα: 10, εντεκα: 11, δωδεκα: 12, μιαμιση: 1.5, εναμισι: 1.5, δυομισι: 2.5,
};
const numberPattern = String.raw`(?:\d+(?:[.,]\d+)?|${Object.keys(NUMBER_WORDS).join('|')})`;
const numeric = value => NUMBER_WORDS[value] ?? Number(value.replace(',', '.'));
const normalize = text => text.toLowerCase().replace(/[άέήίόύώϊΐϋΰς]/g, c =>
  'αεηιουωιιυυσ'['άέήίόύώϊΐϋΰς'.indexOf(c)]);
const matchingText = text => normalize(text.normalize('NFC')).replace(/\s+/g, ' ').trim();
const withinWords = pattern => String.raw`(?<![\p{L}\d])(?:${pattern})(?![\p{L}\d])`;
const startLabel = '(?:ωρα\\s+)?εναρξησ?';
const labelNames = {
  project: '(?:νεο\\s+)?εργο|ονομασια(?:\\s+εργου)?|πελατησ|εργασια',
  address: 'διευθυνση|τοποθεσια|περιοχη',
  contact: 'υπευθυνοσ(?:\\s+εργου)?|υπευθυνη(?:\\s+εργου)?|επαφη',
  phone: 'τηλεφωνο(?:\\s+υπευθυνου)?|κινητο|τηλ\\.?(?:\\s+υπευθυνου)?',
  count: 'αριθμοσ\\s+ατομων|ατομα|προσωπικο|εργαζομενοι',
  duration: 'διαρκεια(?:\\s+εργασιασ)?',
  date: 'ημερομηνια|ημ/νια|ημερα|ημερεσ',
  time: 'ωραριο|ωρα|ωρεσ',
  from: startLabel + '|απο',
  until: 'ληξη|εωσ|μεχρι',
  notes: 'σημειωσεισ|σημειωση|παρατηρησεισ',
};
const labels = new RegExp(
  Object.entries(labelNames).map(([field, names]) => String.raw`(?<${field}>${withinWords(names)})`).join('|'),
  'gu'
);
const dayToken = new RegExp(withinWords([...WEEK, 'σημερα', 'αυριο', 'μεθαυριο'].join('|')), 'gu');
const dateToken = /(?<![\d/:])(?:\d{4}-\d{2}-\d{2}|\d{1,2}\s*([/.-])\s*\d{1,2}(?:\s*\1\s*(?:\d{4}|\d{2}))?)(?![\d/:])/g;
const months = 'ιανουαριου φεβρουαριου μαρτιου απριλιου μαιου ιουνιου ιουλιου αυγουστου σεπτεμβριου οκτωβριου νοεμβριου δεκεμβριου'.split(' ');
const namedDate = new RegExp(String.raw`(?<!\d)(\d{1,2})\s+(${months.join('|')})(?:\s+(\d{4}))?(?![\p{L}\d])`, 'gu');
const hourToken = String.raw`\d{1,2}(?:[:.]\d{2})?`;
const period = withinWords(String.raw`π\.?\s*μ\.?|μ\.?\s*μ\.?|a\.?m\.?|p\.?m\.?|(?:το\s+)?(?:πρωι|μεσημερι|απογευμα|βραδυ)`);
const timeRange = new RegExp(
  String.raw`(?<![\p{L}\d./:])(${hourToken})\s*(${period})?\s*(?:[-–—]|με(?![\p{L}])|εωσ|ωσ|μεχρι)\s*(?:τισ\s+)?(${hourToken})\s*(${period})?(?![\p{L}\d/:]|\.\d|\s*(?:ατομ|ωρ|λεπτ))`,
  'gu'
);
const fixedStart = new RegExp(
  String.raw`${withinWords(startLabel + '|στισ|απο(?:\\s+τισ)?')}\s+(?:στισ\s+)?(${hourToken})\s*(${period})?(?![\p{L}\d/:]|\.\d)`,
  'gu'
);
const durationPattern = new RegExp(String.raw`${withinWords(`(${numberPattern})`)}\s*(ωρεσ|ωρα|ωρ\.?|ωρο|λεπτα|λεπτο|λεπτ\.?)(?!\p{L})`, 'gu');
const quantityPattern = new RegExp(String.raw`${withinWords(`(${numberPattern})`)}\s*(?:ατομ[αο]|εργαζομεν(?:ουσ|ων)|εργατ(?:εσ|ριεσ)|καθαριστ(?:εσ|ριεσ))(?!\p{L})`, 'gu');
const phonePattern = /(?<!\d)(?:\+30[\s.-]*)?[26](?:[ ().-]*\d){9}(?!\d)/;
const relativeDay = {σημερα: 0, αυριο: 1, μεθαυριο: 2};
const dateShift = (date, days) => new Date(date.getFullYear(), date.getMonth(), date.getDate() + days, 12);
const weekday = date => (date.getDay() + 6) % 7;
const dateKey = date => [date.getFullYear(), date.getMonth() + 1, date.getDate()]
  .map(part => String(part).padStart(2, '0')).join('-');
const clockText = minutes => [Math.floor(minutes / 60), minutes % 60].map(part => String(part).padStart(2, '0')).join(':');

function durationText(minutes) {
  const hours = Math.floor(minutes / 60);
  const remainder = minutes % 60;
  return [
    hours ? hours + (hours === 1 ? ' ώρα' : ' ώρες') : '',
    remainder ? remainder + (remainder === 1 ? ' λεπτό' : ' λεπτά') : '',
  ].filter(Boolean).join(' και ');
}

function clockMinutes(value, hint = '') {
  const [hour, minute = 0] = value.split(/[:.]/).map(Number);
  if (hour > 23 || minute > 59) return null;
  const strip = hint.replace(/^το\s+/, '').replace(/[.\s]/g, '');
  const pm = /^(?:μμ|pm|απογευμα|βραδυ|μεσημερι)$/.test(strip);
  const am = /^(?:πμ|am|πρωι)$/.test(strip);
  const adjusted = hour === 12 && am ? 0 : pm && hour > 0 && hour < 12 ? hour + 12 : hour;
  return adjusted * 60 + minute;
}

function readLabels(text) {
  const markers = [...normalize(text).matchAll(labels)].filter(match =>
    /^[ \t]*[:=]/.test(text.slice(match.index + match[0].length))
  );
  const table = {};
  const characters = text.split('');
  markers.forEach((match, index) => {
    const field = Object.keys(match.groups).find(key => match.groups[key] != null);
    const start = match.index + match[0].length;
    const tail = text.slice(start, markers[index + 1]?.index ?? text.length);
    const line = tail.split(/[;\n•|·]/, 1)[0];
    const value = line.replace(/^[ \t]*[:=][ \t]*/, '').trim().replace(/[\s,.;]+$/, '');
    if (value) (table[field] ??= []).push(value);
    characters.fill(' ', match.index, start + line.length);
  });
  return {table, rest: characters.join('')};
}

const escapePattern = value => value.replace(/[.*+?^${}()|[\]\\]/g, character => '\\' + character);

function projectFromMessage(text, title, projects, tips) {
  const source = matchingText(title || text);
  const candidates = projects.map((project, index) => ({ index, name: matchingText(project.name) }))
    .filter(project => project.name && (title
      ? project.name === source
      : new RegExp(withinWords(escapePattern(project.name)), 'u').test(source)));
  // A full project name takes precedence over a name contained in it.
  const matches = candidates.filter(project => !candidates.some(other =>
    other.name !== project.name && new RegExp(withinWords(escapePattern(project.name)), 'u').test(other.name)
  ));
  if (matches.length === 1) return { index: matches[0].index, project: projects[matches[0].index].name };
  if (matches.length > 1) {
    tips.push('Βρέθηκαν περισσότερα έργα. Διάλεξε το σωστό από τη λίστα.');
    return {};
  }
  if (title) return { project: title };
  const task = /(?:καθαρισμ(?:οσ|ο)|καθαριοτητα|πλυσιμο|συντηρηση|απολυμανση)\s+[^,.;!?\n]+/u.exec(normalize(text));
  if (!task) return {};
  const phrase = text.slice(task.index, task.index + task[0].length)
    .split(/\s+(?:στο[ν]?|στη[ν]?|σε|στις|στη|την|την άλλη|αύριο|σήμερα|μεθαύριο|από|για|με|το πρωί|το απόγευμα)\s+|\s+\d/iu, 1)[0].trim();
  return { project: phrase.replace(/^καθαρισμό\s/i, 'Καθαρισμός ').replace(/^./u, c => c.toUpperCase()) };
}

function readDates(text, explicit, today, tips) {
  const folded = normalize(explicit || text);
  const dates = [];
  const mask = folded.split('');
  const dayMatches = [...folded.matchAll(dayToken)];
  const words = dayMatches.map(match => match[0]);
  const weekdays = words.filter(word => WEEK.includes(word)).map(word => WEEK.indexOf(word));
  const relative = words.filter(word => Object.hasOwn(relativeDay, word)).map(word => relativeDay[word]);
  // ISO and complete slash/dash dates take precedence over a time range.
  const addDate = (match, year, month, day) => {
    const y = year ? Number(year) + (String(year).length === 2 ? 2000 : 0) : today.getFullYear();
    let date = new Date(y, month - 1, day, 12);
    if (date.getMonth() !== month - 1 || date.getDate() !== day) dates.push(null);
    else {
      // When the weekday identifies this year's date, keep it in the form
      // even if the request refers to a shift that already took place.
      if (!year && date < today && !weekdays.includes(weekday(date))
          && !relative.some(offset => +dateShift(today, offset) === +date)) {
        date = new Date(y + 1, month - 1, day, 12);
      }
      dates.push(date.getMonth() === month - 1 && date.getDate() === day ? date : null);
    }
    mask.fill(' ', match.index, match.index + match[0].length);
  };
  for (const match of folded.matchAll(namedDate)) addDate(match, match[3], months.indexOf(match[2]) + 1, +match[1]);
  for (const match of folded.matchAll(dateToken)) {
    const [a, b, c] = match[0].split(/\s*[-/.]\s*/);
    // A nearby weekday distinguishes "Δευτέρα 28-12" from an hour range.
    const afterWeekday = dayMatches.some(day => WEEK.includes(day[0]) &&
      day.index < match.index && /^[\s,(]*$/.test(folded.slice(day.index + day[0].length, match.index)));
    if (!explicit && !c && match[1] !== '/' && !afterWeekday) continue;
    if (a.length === 4) addDate(match, a, +b, +c);
    else addDate(match, c, +b, +a);
  }
  const next = /(?:επομεν[ηο]|αλλη)\s+(?:εβδομαδα|βδομαδα)/.test(folded);
  const thisWeek = /(?:αυτη|την\s+τρεχουσα)\s+(?:εβδομαδα|βδομαδα)/.test(folded);
  let candidates = dates;
  if (dates.length === 1 && dates[0] &&
      (relative.some(offset => +dateShift(today, offset) !== +dates[0]) ||
       weekdays.some(day => day !== weekday(dates[0])))) {
    const actualWeekday = new Intl.DateTimeFormat('el-GR', {weekday: 'long'}).format(dates[0]);
    tips.push(`Η ημερομηνία του μηνύματος πέφτει ${actualWeekday}. Επιβεβαίωσε την ημέρα πριν την καταχώρηση.`);
  }
  if (!dates.length) {
    candidates = relative.map(offset => dateShift(today, offset));
    if (next || thisWeek) {
      const first = dateShift(today, (next ? 7 : 0) - weekday(today));
      candidates.push(...(weekdays.length ? weekdays : [0, 1, 2, 3, 4])
        .map(day => dateShift(first, day)).filter(day => day >= today));
    } else {
      const nextDay = /(?:επομεν[ηο]|αλλη)\s+/.test(folded);
      candidates.push(...weekdays.map(day => dateShift(today, nextDay ? 7 + day - weekday(today)
        : (day - weekday(today) + 7) % 7)));
    }
  }
  const result = { timeText: explicit ? text : mask.join('') };
  if (!candidates.length) return result;
  const sorted = [...new Set(candidates.map(Number))].sort((a, b) => a - b);
  const days = sorted.map(value => Math.round((value - sorted[0]) / 86400000));
  if (candidates.some(day => !day) || days.at(-1) > 6) {
    tips.push('Έλεγξε τις ημερομηνίες του μηνύματος. Η αναζήτηση καλύπτει έως επτά ημέρες.');
    return result;
  }
  if (sorted[0] < +today) {
    tips.push('Η ημερομηνία του μηνύματος έχει περάσει. Διάλεξε νέα ημερομηνία για αναζήτηση.');
  }
  return {...result, first: dateKey(new Date(sorted[0])), days};
}

function parseMessage(raw, projects, today) {
  const text = raw.trim().normalize('NFC');
  const {table, rest} = readLabels(text);
  const tips = [];
  const value = field => {
    const choices = [...new Set(table[field] ?? [])];
    if (choices.length > 1) tips.push('Βρέθηκαν διαφορετικές τιμές στο μήνυμα. Έλεγξε τα αντίστοιχα πεδία.');
    return choices.length === 1 ? choices[0] : '';
  };
  const result = projectFromMessage(rest, value('project'), projects, tips);
  const restFolded = normalize(rest);
  const address = /(?<!\p{L})(?:οδοσ|οδου|λεωφ\.?|λεωφοροσ|β\.?ι\.?π\.?ε\.?)\s+[^;!\n]+/u.exec(restFolded);
  const area = /(?<!\p{L})(?:στην|στη|στον|στο)\s+([\p{L}]+(?:\s+[\p{L}]+)?(?:\s+\d{1,4}[α-ω]?)?)(?=[,.;!\n]|$)/u.exec(restFolded);
  const contact = /(?:^|[\s,.(])(?:υπευθυνοσ|υπευθυνη|επαφη)\s+(?:ο\s+|η\s+)?([^;!,.\n]+)/u.exec(restFolded);
  const phone = phonePattern.exec(value('phone') || rest);
  const areaText = area && area[1] !== matchingText(result.project || '')
    ? rest.slice(area.index + area[0].lastIndexOf(area[1]), area.index + area[0].length).trim() : '';
  result.address = value('address') || (address ? rest.slice(address.index, address.index + address[0].length)
    .split(/\s+(?:αυριο|σήμερα|αύριο|στις|από|τηλ\p{L}*|υπεύθυν\p{L}*|χρειάζ\p{L}*)(?!\p{L})/iu, 1)[0].trim()
    : areaText);
  result.contact = value('contact') || (contact ? rest.slice(contact.index + contact[0].lastIndexOf(contact[1]),
    contact.index + contact[0].length).trim() : '');
  result.phone = phone?.[0] || '';
  result.notes = value('notes');
  const withoutPhone = phone ? rest.replace(phone[0], ' ') : rest;
  const dated = readDates(withoutPhone, value('date'), today, tips);
  result.first = dated.first;
  result.days = dated.days;
  const schedule = normalize(dated.timeText);
  const count = normalize(value('count'));
  const rangedCount = new RegExp(String.raw`${numberPattern}\s*(?:[-–—/]|η|εωσ|μεχρι)\s*${numberPattern}\s*(?:ατομ|εργαζ|εργατ|καθαριστ)`, 'u')
    .test(schedule);
  const counts = [...new Set((count ? [...count.matchAll(new RegExp(withinWords(numberPattern), 'gu'))]
    : [...schedule.matchAll(quantityPattern)]).map(m => numeric(m[1] ?? m[0])))];
  if (!rangedCount && counts.length === 1 && Number.isInteger(counts[0]) && counts[0] >= 1 && counts[0] <= 200) result.count = counts[0];
  else if (rangedCount || counts.length > 1) tips.push('Βρέθηκαν διαφορετικοί αριθμοί ατόμων.');

  const durationLabel = normalize(value('duration'));
  const hours = [...(durationLabel || schedule).matchAll(durationPattern)];
  let duration;
  if (hours.length && (hours.length === 1 || (hours.length === 2 && hours[1][2].startsWith('λεπτ')
      && hours[0][2].startsWith('ωρ') && /^(?:\s|και)*$/.test(
        (durationLabel || schedule).slice(hours[0].index + hours[0][0].length, hours[1].index))))) {
    duration = hours.reduce((sum, match) => sum + numeric(match[1]) * (match[2].startsWith('ωρ') ? 60 : 1), 0);
  } else if (durationLabel && new RegExp(String.raw`^${numberPattern}$`, 'u').test(durationLabel)) {
    duration = numeric(durationLabel) * 60;
  }

  const from = normalize(value('from'));
  const until = normalize(value('until'));
  const timeSource = normalize(value('time')) || schedule;
  const ranges = [...timeSource.matchAll(timeRange)];
  const dayparts = ['πρωι', 'μεσημερι', 'απογευμα', 'βραδυ']
    .filter(part => new RegExp(withinWords(part), 'u').test(timeSource));
  const hint = dayparts.length === 1 ? dayparts[0] : '';
  let start, end;
  const labelledHour = new RegExp(String.raw`^(${hourToken})\s*(${period})?$`, 'u');
  const pair = from.match(labelledHour), last = until.match(labelledHour);
  if (from || until) {
    if (pair) start = clockMinutes(pair[1], pair[2] || last?.[2] || hint);
    if (last) end = clockMinutes(last[1], last[2] || pair?.[2] || hint);
  } else if (ranges.length === 1) {
    const [, a, aPeriod, b, bPeriod] = ranges[0];
    start = clockMinutes(a, aPeriod || bPeriod || hint);
    end = clockMinutes(b, bPeriod || aPeriod || hint);
    // "7 το πρωί με 3 το μεσημέρι" uses a different period at each endpoint.
    if (start != null && end != null && start >= end && bPeriod && !aPeriod) {
      start = clockMinutes(a);
    }
  } else if (!ranges.length) {
    const starts = [...timeSource.matchAll(fixedStart)];
    const fixed = starts.length === 1 ? starts[0] : timeSource.trim().match(labelledHour);
    if (fixed) start = clockMinutes(fixed[1], fixed[2] || hint);
    else if (hint) {
      start = {πρωι: 480, μεσημερι: 720, απογευμα: 840, βραδυ: 1080}[hint];
      tips.push('Έλεγξε την ενδεικτική ώρα έναρξης.');
    }
  }
  duration = Math.round(duration);
  if (start != null && end != null && end > start && duration > 0 && end - start !== duration) {
    tips.push('Το ωράριο αντιστοιχεί σε '+durationText(end - start)+
      ', ενώ το μήνυμα αναφέρει '+durationText(duration)+'. Έλεγξε την έναρξη και τη λήξη.');
  }
  if (start != null && end == null && duration) end = start + duration;
  if (start == null && end != null && duration) start = end - duration;
  if (start != null && start >= 0 && start < 1440) result.from = clockText(start);
  if (end != null && end >= 0 && end < 1440 && (start == null || end > start)) result.until = clockText(end);
  return {...result, tips: [...new Set(tips)]};
}
