// Theme, language and motion before first paint (no flash). Classic script: runs before CSS paints.
try {
  const t = localStorage.getItem('hitl.theme'); if (t === 'light' || t === 'dark') document.documentElement.dataset.theme = t;
  if (localStorage.getItem('hitl.lang') === 'th') document.documentElement.lang = 'th';
  const p = localStorage.getItem('hitl.paper'); if (p === 'day' || p === 'night') document.documentElement.dataset.paper = p;
  if (localStorage.getItem('hitl.motion') === 'off') document.documentElement.dataset.motion = 'off';
} catch (e) { /* storage blocked: defaults */ }
