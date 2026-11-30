// Small helpers shared by the student and lecturer pages.
const $ = (id) => document.getElementById(id);

/** Creates an element. Text always goes through textContent, so user text can never become HTML. */
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === 'class') node.className = value;
    else if (key === 'text') node.textContent = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c != null && c !== false));
  return node;
}

const ICONS = {
  pulse: 'M3 12h4l3-8 4 16 3-8h4',
  check: 'M5 13l4 4L19 7',
  checkCircle: 'M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z',
  alert: 'M12 9v4m0 4h.01M10.3 3.9L2.5 17.5A2 2 0 004.2 20.5h15.6a2 2 0 001.7-3L13.7 3.9a2 2 0 00-3.4 0z',
  chat: 'M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.4-4 8-9 8a9.9 9.9 0 01-4.3-.9L3 20l1.4-3.7A7.4 7.4 0 013 12c0-4.4 4-8 9-8s9 3.6 9 8z',
  x: 'M6 18L18 6M6 6l12 12',
};
function icon(name) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('fill', 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', '2');
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('stroke-linecap', 'round');
  path.setAttribute('stroke-linejoin', 'round');
  path.setAttribute('d', ICONS[name]);
  svg.appendChild(path);
  return svg;
}

function toast(message, bad = false) {
  const node = el('div', { class: 'toast out' + (bad ? ' bad' : ''), role: 'status' }, el('span', { class: 'dot ok' }), el('span', { text: message }));
  $('toasts').appendChild(node);
  requestAnimationFrame(() => node.classList.remove('out'));
  setTimeout(() => {
    node.classList.add('out');
    setTimeout(() => node.remove(), 300);
  }, 3200);
}

function banner(kind, text) {
  const names = { ok: 'checkCircle', warn: 'alert', bad: 'alert', info: 'checkCircle' };
  return el('div', { class: 'banner ' + kind, role: kind === 'bad' ? 'alert' : 'status' }, icon(names[kind]), el('span', { text }));
}

function initials(name) {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase();
}

function clock(iso) {
  return new Date(iso).toLocaleTimeString('he-IL', { hour: '2-digit', minute: '2-digit' });
}

/**
 * Turns the LLM's Markdown answer into simple HTML (headings, lists, tables, bold, code).
 * Everything is escaped first, so the answer cannot inject markup.
 */
function renderMarkdown(text) {
  const esc = (s) => s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  const inline = (s) => esc(s).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>').replace(/`([^`]+)`/g, '<code>$1</code>');
  const out = [];
  let list = null;
  let table = null;
  const flush = () => {
    if (list) out.push('<ul>' + list.map((i) => '<li>' + i + '</li>').join('') + '</ul>');
    if (table) {
      const [head, ...rows] = table;
      out.push('<table><thead><tr>' + head.map((c) => '<th>' + c + '</th>').join('') + '</tr></thead><tbody>' +
        rows.map((r) => '<tr>' + r.map((c) => '<td>' + c + '</td>').join('') + '</tr>').join('') + '</tbody></table>');
    }
    list = table = null;
  };
  for (const raw of String(text).split(/\r?\n/)) {
    const line = raw.trim();
    const bullet = line.match(/^(?:[-*•]|\d+[.)])\s+(.*)$/);
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    if (/^\|.*\|$/.test(line)) {
      if (list) flush();
      if (/^\|[\s:|-]+\|$/.test(line)) continue; // the |---|---| separator row
      (table = table || []).push(line.slice(1, -1).split('|').map((c) => inline(c.trim())));
    } else if (bullet) {
      if (table) flush();
      (list = list || []).push(inline(bullet[1]));
    } else {
      flush();
      if (heading) out.push('<h4>' + inline(heading[1]) + '</h4>');
      else if (line && !/^-{3,}$/.test(line)) out.push('<p>' + inline(line) + '</p>');
    }
  }
  flush();
  return out.join('');
}
