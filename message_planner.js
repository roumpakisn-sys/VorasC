// Message and reply text stay inside the component. Only structured fields are submitted.
const instances = new WeakMap();
function mount(root) {
const $ = id => root.querySelector('#'+id);
let today, projects, send, pending, nonce, token, people, staff, timer;
let closing=false;

function dismiss(){
 if(closing || $('dismiss').disabled || !root.open)return;
 closing=true;
 clearTimeout(timer);
 root.classList.add('closing');
 // Keep the native modal and its backdrop mounted through the last frame.
 const finish=()=>{
  if(!root.open)return;
  root.close();
  send('request',{action:'close'});
 };
 const fade=root.getAnimations().find(a=>a.animationName==='planner-out');
 if(fade)fade.finished.then(finish,finish);
 else finish(); // reduced motion
}
$('dismiss').onclick=$('return').onclick=dismiss;
root.oncancel=event=>{event.preventDefault();dismiss()};
let outside=false;
function onBackdrop(event){
 const box=root.getBoundingClientRect();
 return event.target===root && (event.clientX<box.left || event.clientX>box.right ||
  event.clientY<box.top || event.clientY>box.bottom);
}
root.onpointerdown=event=>{outside=onBackdrop(event)};
root.onclick=event=>{if(outside && onBackdrop(event))dismiss();outside=false};
const external = i => staff[i].external;
function tag(name,value,cls=''){const e=document.createElement(name);e.className=cls;e.textContent=value;return e}
function btn(label,fn,cls=''){const b=tag('button',label,cls);b.type='button';b.onclick=fn;return b}
const week=['Δευτέρα','Τρίτη','Τετάρτη','Πέμπτη','Παρασκευή','Σάββατο','Κυριακή'];
const add=(d,n)=>new Date(d.getFullYear(),d.getMonth(),d.getDate()+n,12);
const dow=d=>(d.getDay()+6)%7, pad=n=>String(n).padStart(2,'0');
const iso=d=>[d.getFullYear(),pad(d.getMonth()+1),pad(d.getDate())].join('-');
const short=d=>pad(d.getDate())+'/'+pad(d.getMonth()+1);
const dayName=d=>week[dow(d)]+' '+short(d), fold=matchingText;
const clock=m=>pad(Math.floor(m/60))+':'+pad(m%60), mins=s=>Number(s.slice(0,2))*60+Number(s.slice(3,5));
const span=s=>clock(s.a)+'–'+clock(s.b);
let days=[], options=[], slots=[], active, chosen=[], request;
let exactStart=false;
const keys=['project','address','phone','contact','count','hours','from','until','first','notes'];
const edited=new Set();
const setPressed=(b,on)=>b.setAttribute('aria-pressed',String(on));
function invalidate(reason='Τα στοιχεία άλλαξαν. Κάνε νέα αναζήτηση για ενημερωμένες προτάσεις.'){
 $('status').hidden=true;
 $('final').hidden=true;
 cancelReview();
 $('results').hidden=$('response').hidden=true;$('blank').hidden=false;$('blank').textContent=reason;
 $('resultCount').textContent='';$('reply').value='';active=null;slots=[];options=[];chosen=[];
}
function mark(text,warn=false){
 $('feedback').textContent=text;$('feedback').className='note '+(warn?'warn':'ok');
}
function paintDays(){
 const d=$('first').valueAsDate;
 $('days').replaceChildren();if(!d)return;
 const first=new Date($('first').value+'T12:00:00');
 for(let i=0;i<7;i++){
  const date=add(first,i);
  const b=btn(week[dow(date)].slice(0,3),()=>{
   edited.add('days');
   days=days.includes(i)?days.filter(n=>n!==i):[...days,i].sort();
   paintDays();
   invalidate();
  });
  b.append(tag('span',short(date)));setPressed(b,days.includes(i));$('days').append(b);
 }
}
function fillEndFromDuration(){
 if(!exactStart || edited.has('until'))return;
 const start=$('from').value;
 const hours=$('hours');
 const end=start && hours.value && hours.validity.valid
  ? mins(start)+Math.round(Number(hours.value)*60) : null;
 $('until').value=end!=null && end<1440 ? clock(end) : '';
}
function analyze(){
 const raw=$('msg').value;
 if(!raw.trim()){
  mark('Επικόλλησε πρώτα ένα μήνυμα.',true);
  $('msg').focus();
  return;
 }
 const result=parseMessage(raw,projects,today);
 invalidate('Συμπλήρωσε τα απαραίτητα στοιχεία για να δεις διαθέσιμα συνεργεία.');
 const priorDate=$('first').value;
 for(const key of keys){
  if(!edited.has(key))$(key).value=result[key] ?? '';
 }
 exactStart=result.exactStart;
 fillEndFromDuration();
 if(!edited.has('project') && !edited.has('existing')){
  $('existing').value=result.index == null ? '' : String(result.index);
 }
 updateProject();
 if(!edited.has('days')){
  days=$('first').value===result.first ? result.days || [] : $('first').value ? [0] : [];
 }else if(priorDate!==$('first').value){
  days=$('first').value ? [0] : [];
  edited.delete('days');
 }
 paintDays();
 const required={'project':'έργο','count':'άτομα','hours':'διάρκεια','first':'ημερομηνία',
  'from':'ώρα έναρξης','until':'ώρα λήξης'};
 const missing=Object.entries(required).filter(([id])=>!$(id).validity.valid||!$(id).value.trim())
  .map(([,label])=>label);
 if(!days.length && $('first').value)missing.push('ημέρες αναζήτησης');
 $('find').disabled=false;
 const tips=result.tips;
 if(missing.length)tips.unshift('Συμπλήρωσε ή διόρθωσε '+missing.join(', ')+'.');
 mark(tips.join(' ')||'Ελέγξτε τα στοιχεία που συμπληρώθηκαν.',Boolean(missing.length || tips.length));
 if(!missing.length)search();
 else $('feedback').scrollIntoView({block:'nearest'});
}

function updateProject(){
 const existing=$('existing').value;
 $('project').readOnly=existing!=='';
 if(existing!=='')$('project').value=projects[Number(existing)].name;
}
$('existing').onchange=()=>{
 edited.add('existing');
 if(!$('existing').value)$('project').value='';
 updateProject();
 invalidate();
};
$('analyze').onclick=analyze;
$('first').onchange=()=>{days=$('first').value?[0]:[];paintDays();invalidate()};
$('request').oninput=e=>{
 edited.add(e.target.id);
 if(e.target.id==='from'||e.target.id==='hours')fillEndFromDuration();
 if(['color','contact','phone','notes'].includes(e.target.id)){cancelReview();return}
 invalidate();mark('Έλεγξε τα στοιχεία και κάνε νέα αναζήτηση.')
};
$('request').onsubmit=e=>{e.preventDefault();if(!$('find').disabled)search(true)};
$('msg').oninput=()=>{
 invalidate('Πάτησε «Ανάλυση μηνύματος» για το νέο κείμενο.');
 mark('Τα πεδία ενημερώνονται με την ανάλυση του μηνύματος.',true);
 $('find').disabled=!!$('msg').value.trim()
};
function clear(){
 edited.clear();
 exactStart=false;
 $('msg').value='';
 $('request').reset();
 $('color').value='Πορτοκαλί';
 updateProject();
 days=[];paintDays();$('find').disabled=false;
 invalidate('Εδώ θα δεις το διαθέσιμο συνεργείο και τις βάρδιες της ημέρας.');
 mark('Επικόλλησε ένα μήνυμα ή συμπλήρωσε τα πεδία.');
}
$('clear').onclick=()=>{clear();$('msg').focus()};

function status(message,warn=false){
 $('status').textContent=message;
 $('status').className='note '+(warn?'warn':'ok');
 $('status').hidden=!message;
 if(message)$('status').scrollIntoView({block:'nearest'});
}
function dispatch(action, payload){
 if(pending||closing)return;
 pending=crypto.randomUUID();
 $('dismiss').disabled=action==='save';
 $('workspace').inert=true;
 status({search:'Αναζήτηση διαθέσιμων συνεργείων…', review:'Έλεγχος διαθεσιμότητας…',save:'Καταχώρηση στο Gantt…'}[action]);
 timer=setTimeout(()=>{
  if(action==='save'){
   $('dismiss').disabled=false;
   status('Η επιβεβαίωση καθυστερεί. Έλεγξε το Gantt πριν επιχειρήσεις άλλη καταχώρηση.',true);
  }else{
   pending=null;
   $('workspace').inert=false;
   status('Η απάντηση καθυστερεί. Δοκίμασε ξανά.',true);
  }
 },30000);
 send('request',{action,request_id:pending,...payload})
}
function search(manual=false){
 invalidate();$('find').disabled=false;
 if(!$('request').checkValidity()||!$('project').value.trim()){mark('Έλεγξε τα υποχρεωτικά πεδία και τις επιτρεπόμενες τιμές.',true);$('request').reportValidity();return}
 if(!days.length){mark('Διάλεξε τουλάχιστον μία ημέρα.',true);return}
 const a=mins($('from').value),end=mins($('until').value),len=Math.round(60*Number($('hours').value)),n=Number($('count').value);
 if(a+len>end){mark('Η εργασία δεν χωρά στο χρονικό διάστημα. Άλλαξε τη διάρκεια ή τις ώρες.',true);return}

 request={n,len,project:$('project').value.trim(),address:$('address').value.trim()};
 const existing=$('existing').value;
 const project=existing===''?null:projects[Number(existing)].id;
 if(manual)mark('Η αναζήτηση γίνεται με τα στοιχεία που επέλεξες.');
 dispatch('search',{fields:{
  project,custom_project:project===null?request.project:'',
  count:n,duration:len,days,first:$('first').value,from:$('from').value,until:$('until').value
 }});
}
function showResult(result){
 token=result.token;
 staff=result.people;
 people=staff.map(p=>p.name);
 request.project=result.title;
 const {n,len}=request;
 for(const day of result.days){
  const d=new Date(day.date+'T12:00:00');
  const rows=day.schedule.map(r=>({a:r.start,b:r.end,title:r.title,names:r.names,vacant:r.vacant}));
  for(const slot of day.slots){
   const free=$('type').value==='only'?slot.team.filter(external):slot.team;
   if(free.length>=n)slots.push({d,a:slot.start,b:slot.start+len,free,rows,ext:slot.external});
  }
 }
 if(!slots.length){
  invalidate('Δεν βρέθηκε πλήρης ομάδα. Δοκίμασε άλλες ημέρες, μεγαλύτερο εύρος ωρών ή διαφορετικό συνεργείο.');
  $('blank').scrollIntoView({block:'nearest'});
  return
 }
 $('allSlots').replaceChildren(...slots.map((s,i)=>new Option(dayName(s.d)+' · '+span(s)+' · '+s.ext+' εξωτ. / '+s.free.length+' διαθέσιμοι',i)));
 $('allSlots').onchange=()=>select(slots[Number($('allSlots').value)]);
 // Leave the dropdown chronological. Rank a separate copy for the three suggestions.
 const ranked=[...slots].sort((l,r)=>r.ext-l.ext||r.free.length-l.free.length||l.d-r.d||l.a-r.a);
 for(const distinct of [true,false]){
  for(const s of ranked){
   if(options.length===3)break;
   if(options.some(o=>o.d===s.d&&(distinct||Math.abs(o.a-s.a)<30)))continue;
   options.push(s)
  }
 }
 $('resultCount').textContent=options.length+(options.length===1?' επιλογή':' επιλογές');
 $('results').hidden=false;$('blank').hidden=true;$('crew').open=false;
 select(options[0]);
 if(root.clientWidth<930)$('resultCount').scrollIntoView({block:'center'})
}
function nearby(delta){return slots.find(s=>s.d===active.d&&s.a===active.a+delta)}
function select(s,keep=false){
 if(!s)return;
 const prior=keep?chosen.filter(i=>s.free.includes(i)):[];
 $('allSlots').value=slots.indexOf(s);
 active=s;chosen=[...prior,...s.free.filter(i=>!prior.includes(i))].slice(0,request.n);
 $('choices').replaceChildren(...options.map(o=>{
  const b=btn('',()=>select(o),'option');setPressed(b,o===s);
  b.append(tag('span',week[dow(o.d)].slice(0,3)+' '+short(o.d)),tag('strong',span(o)),tag('small',o.ext>=request.n?'Εξωτερικό συνεργείο':'Μικτή ομάδα'));
  return b
 }));
 $('dateLabel').textContent=dayName(s.d);$('time').textContent=span(s);
 $('earlier').disabled=!nearby(-15);$('later').disabled=!nearby(15);
 const min=0,max=1440,pct=m=>100*m/(max-min)+'%';
 $('axis').replaceChildren();
 for(let i=0;i<=8;i++){const t=tag('span',clock(Math.round(min+(max-min)*i/8)));t.style.left=(i*12.5)+'%';$('axis').append(t)}
 $('lanes').style.setProperty('--start',pct(s.a-min));$('lanes').style.setProperty('--width',pct(s.b-s.a));
 $('title').textContent=request.project;
 $('other').replaceChildren();
 $('details').textContent=s.rows.length?'Πάτησε μια γκρι μπάρα για να δεις τη βάρδια.':'Δεν υπάρχουν άλλες βάρδιες την ίδια ημέρα.';
 for(const r of s.rows){
  const lane=tag('div','','grey'),info=r.title+' · '+span(r)+' · '+[...r.names,...(r.vacant?[r.vacant+' κενές θέσεις']:[])].join(', ');
  const bar=btn(r.title+' · '+span(r),()=>{$('details').textContent=info});
  bar.title=info;bar.style.left=pct(r.a-min);bar.style.width=pct(r.b-r.a);lane.append(bar);$('other').append(lane)
 }
 renderTeam();writeReply()
}
function renderTeam(){
 $('size').textContent='Ομάδα '+chosen.length+'/'+request.n;
 $('members').replaceChildren(...chosen.map(i=>tag('span',people[i])));
 $('pool').replaceChildren(...active.free.map(i=>{
  const l=tag('label',''),c=document.createElement('input');c.type='checkbox';c.checked=chosen.includes(i);c.disabled=!c.checked&&chosen.length>=request.n;
  c.onchange=()=>{chosen=c.checked?[...chosen,i]:chosen.filter(id=>id!==i);renderTeam()};
  l.append(c,tag('span',people[i]+(external(i)?' · Εξωτερικό':' · Άλλο συνεργείο')));return l
 }));
 const ready=chosen.length===request.n;$('final').hidden=$('response').hidden=!ready;
 cancelReview();
 if(!ready)$('members').append(tag('span','Χρειάζονται ακόμη '+(request.n-chosen.length)+' άτομα'));
}
$('earlier').onclick=()=>select(nearby(-15),true);$('later').onclick=()=>select(nearby(15),true);
$('resetCrew').onclick=()=>{chosen=active.free.slice(0,request.n);renderTeam()};
function writeReply(){
 if(!active)return;
 const area=request.address?' ('+request.address+')':'';
 const word=request.n===1?'ατόμου':'ατόμων';
 $('reply').value='Καλημέρα σας,'+' για το αίτημά σας «'+request.project+'»'+area+' μπορούμε να προτείνουμε '+dayName(active.d)+', '+span(active)+', με συνεργείο '+request.n+' '+word+'. Σας εξυπηρετεί το συγκεκριμένο ωράριο;';
 $('copyInfo').textContent='Προσχέδιο για επεξεργασία. Δεν αποστέλλεται αυτόματα.';
}
$('reply').oninput=()=>{$('copyInfo').textContent='Το προσχέδιο άλλαξε. Η επιλογή νέου ωραρίου θα δημιουργήσει νέο κείμενο.'};
$('rewrite').onclick=writeReply;
$('copy').onclick=async()=>{
 const text=$('reply').value.trim();
 if(!text){$('copyInfo').textContent='Γράψε πρώτα την απάντηση.';return}
 try{await navigator.clipboard.writeText(text);$('copyInfo').textContent='Αντιγράφηκε στο πρόχειρο. Δεν έγινε αποστολή.'}
 catch{ $('reply').focus();$('reply').select();$('copyInfo').textContent='Το κείμενο επιλέχθηκε. Πάτησε Ctrl+C για αντιγραφή.' }
};

function cancelReview(){
 nonce=null;
 $('review').hidden=false;
 $('confirmation').hidden=true;
}
$('edit').onclick=cancelReview;
$('review').onclick=()=>{
 if(!active||chosen.length!==request.n)return;
 dispatch('review',{token,day:iso(active.d),start:active.a,chosen:chosen.map(i=>staff[i].id),
  color:$('color').value,details:{address:request.address,contact_name:$('contact').value,
  contact_phone:$('phone').value,notes:$('notes').value}})
};
let reviewed;
function summary(r,saved=false){
 return [
  (r.new?(saved?'Δημιουργήθηκε νέο έργο · ':'Θα δημιουργηθεί νέο έργο · '):'Υπάρχον έργο · ')+r.title,
  r.day+' · '+r.start+'–'+r.end+' · '+r.color,
  'Ομάδα ('+r.names.length+') · '+r.names.join(', '),
  r.address,r.contact_phone,r.notes,
  saved?'Καταχωρήθηκε μία βάρδια για κάθε μέλος της ομάδας.':'Η καταχώρηση θα προσθέσει μία βάρδια για κάθε μέλος της ομάδας.'
 ].filter(Boolean).join('\n');
}
function showReview(r){
 reviewed=r;
 nonce=r.nonce;
 $('summary').textContent=summary(r);
 $('review').hidden=true;
 $('confirmation').hidden=false;
 $('confirmation').scrollIntoView({block:'nearest'});
}
$('save').onclick=()=>{if(nonce)dispatch('save',{token,nonce})};

return component=>{
 if(closing)return;
 const data=component.data;
 send=component.setTriggerValue;
 if(!today){
  today=new Date(data.today+'T12:00:00');
  $('first').min=data.today;
  projects=data.projects;
  const counts=new Map();
  for(const p of projects)counts.set(fold(p.name),(counts.get(fold(p.name))||0)+1);
  projects.forEach((p,i)=>{
   const label=counts.get(fold(p.name))>1?p.name+' · '+p.id:p.name;
   $('existing').append(new Option(label,i))
  });
  $('color').replaceChildren(...data.colors.map(c=>new Option(c,c)));
  clear();
  root.showModal();
 }
 if(!pending||data.response!==pending)return;
 clearTimeout(timer);
 pending=null;
 $('dismiss').disabled=false;
 $('workspace').inert=false;
 status('');
 if(data.error){
  invalidate(data.error);
  status(data.error,true)
 }else if(data.result)showResult(data.result);
 else if(data.review)showReview(data.review);
 else if(data.saved){
  $('summary').textContent=summary(reviewed,true);
  $('workspace').firstElementChild.hidden=true;
  $('results').parentElement.hidden=true;
  $('workspace').style.gridTemplateColumns='1fr';
  $('review').hidden=$('edit').hidden=$('save').hidden=true;
  $('return').hidden=false;
  status('Η εργασία καταχωρήθηκε στο Gantt. Κλείσε το παράθυρο για να δεις το ενημερωμένο πρόγραμμα.');
 }
};
}

export default function render(component) {
 const root=component.parentElement.querySelector('.planner');
 if(!instances.has(root))instances.set(root,mount(root));
 instances.get(root)(component);
}
