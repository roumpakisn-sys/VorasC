const instances = new WeakMap();

function mount(dialog) {
  const form = dialog.querySelector('form');
  const unavailable = form.elements.unavailable;
  const reason = form.elements.reason;
  const shifts = form.querySelector('[data-shifts]');
  const error = form.querySelector('.daily-error');
  const submit = form.querySelector('[type="submit"]');
  const cancel = Array.from(dialog.querySelectorAll('[data-dismiss]'));
  let send, pending, closing = false, started = false, hasShifts = false;

  function showChoice() {
    reason.required = unavailable.checked;
    reason.disabled = !unavailable.checked;
    shifts.hidden = !unavailable.checked || !hasShifts;
    submit.textContent = shifts.hidden ? 'Αποθήκευση' : 'Δήλωση και αφαίρεση';
  }

  function dismiss() {
    if (closing || pending || !dialog.open) return;
    closing = true;
    dialog.classList.add('closing');
    const finish = () => {
      dialog.close();
      send('request', {action: 'close'});
    };
    const fade = dialog.getAnimations().find(animation => animation.animationName === 'daily-availability-out');
    if (fade) fade.finished.then(finish, finish);
    else finish();
  }

  let outside = false;
  function onBackdrop(event) {
    const rect = dialog.getBoundingClientRect();
    return event.target === dialog && (event.clientX < rect.left || event.clientX > rect.right ||
                                       event.clientY < rect.top || event.clientY > rect.bottom);
  }
  cancel.forEach(button => button.onclick = dismiss);
  dialog.oncancel = event => { event.preventDefault(); dismiss(); };
  dialog.onpointerdown = event => { outside = onBackdrop(event); };
  dialog.onclick = event => {
    if (outside && onBackdrop(event)) dismiss();
    outside = false;
  };
  unavailable.onchange = showChoice;
  form.onsubmit = event => {
    event.preventDefault();
    if (pending || closing) return;
    error.hidden = true;
    const eventId = Date.now().toString(36);
    pending = eventId;
    const request = {action: 'save', request_id: eventId, unavailable: unavailable.checked, reason: reason.value};
    form.inert = true;
    cancel.forEach(button => button.disabled = true);
    send('request', request);
  };

  return component => {
    if (closing) return;
    send = component.setTriggerValue;
    const data = component.data;
    if (!started) {
      started = true;
      dialog.querySelector('[data-person]').textContent = data.employee + ' · ' + data.date;
      reason.value = data.reason;
      hasShifts = data.shifts.length > 0;
      shifts.querySelector('ul').replaceChildren(...data.shifts.map(shift => {
        const row = document.createElement('li');
        row.textContent = shift.project + ' · ' + shift.day + ' · ' + shift.hours;
        return row;
      }));
      showChoice();
      dialog.showModal();
    }
    if (!pending || data.response !== pending) return;
    pending = null;
    form.inert = false;
    cancel.forEach(button => button.disabled = false);
    if (data.saved) dismiss();
    else if (data.error) {
      error.textContent = data.error;
      error.hidden = false;
    }
  };
}

export default function render(component) {
  const dialog = component.parentElement.querySelector('.daily-availability-dialog');
  if (!instances.has(dialog)) instances.set(dialog, mount(dialog));
  instances.get(dialog)(component);
}
