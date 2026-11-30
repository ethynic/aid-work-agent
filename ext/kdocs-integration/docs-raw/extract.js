(function () {
  var root = document.querySelector('main .markdown-body');
  if (!root) return 'NO_CONTENT';

  function cellText(el) {
    var t = '';
    el.querySelectorAll('p,br').forEach(function (b) {
      if (b.tagName === 'BR') t += ' ';
    });
    t = el.innerText.replace(/\s*\n\s*/g, ' ').replace(/\|/g, '\\|').trim();
    return t;
  }

  function walk(n, d) {
    if (d > 40) return '';
    if (n.nodeType === 3) return n.textContent;
    if (n.nodeType !== 1) return '';
    var t = n.tagName;
    if (/^(SCRIPT|STYLE|SVG|IMG|BUTTON|NAV|ASIDE|INPUT)$/.test(t)) return '';
    var cls = (n.className || '').toString();
    var kids = '';
    for (var i = 0; i < n.childNodes.length; i++) kids += walk(n.childNodes[i], d + 1);

    if (/^H[1-6]$/.test(t)) return '\n\n' + '#'.repeat(+t[1]) + ' ' + kids.trim() + '\n\n';
    if (t === 'TABLE') {
      var rows = Array.from(n.querySelectorAll('tr'));
      if (!rows.length) return '\n\n' + kids.trim() + '\n\n';
      var out = '\n\n';
      rows.forEach(function (tr, ri) {
        var cells = Array.from(tr.children).map(cellText);
        out += '| ' + cells.join(' | ') + ' |\n';
        if (ri === 0 && tr.children[0] && /^TH$/.test(tr.children[0].tagName)) {
          out += '|' + cells.map(function () { return ' --- '; }).join('|') + '|\n';
        }
      });
      return out + '\n';
    }
    if (t === 'PRE') return '\n\n```\n' + kids.trim() + '\n```\n\n';
    if (t === 'A' && n.getAttribute('href')) {
      var href = n.getAttribute('href');
      return '[' + kids.trim() + '](' + href + ')';
    }
    if (t === 'LI') return '\n- ' + kids.trim();
    if (t === 'P') return '\n\n' + kids.trim() + '\n\n';
    if (t === 'DIV' || t === 'SECTION' || t === 'SPAN') return kids;
    return kids;
  }

  var md = walk(root, 0)
    .replace(/\n{3,}/g, '\n\n')
    .replace(/[ \t]+\n/g, '\n');
  return '# ' + document.title.trim() + '\n\n来源: ' + location.href + '\n\n' + md;
})()
