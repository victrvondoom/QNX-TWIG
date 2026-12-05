// The one way pages build DOM: textContent only, never innerHTML, so every
// value from the server stays text. Shared by the landing, sign-in and console pages.
export const $ = (s) => document.querySelector(s);
export const h = (tag, attrs = {}, ...kids) => {
  const e = tag === 'svg' || ['g', 'circle', 'line', 'text', 'title'].includes(tag)
    ? document.createElementNS('http://www.w3.org/2000/svg', tag) : document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else e.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) e.append(k instanceof Node ? k : String(k));
  return e;
};
