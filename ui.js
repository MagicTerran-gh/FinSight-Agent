"use strict";
const $ = id => document.getElementById(id);
const colors = ['#087f73', '#466cdf', '#df762d', '#903bc4', '#be416d', '#558339', '#0c89ae', '#8d5730'];
const ratios = ['growth', 'net', 'margin', 'intensity'];
let db, selected = ['AAPL', 'MSFT', 'NVDA'],
  historyLog = [],
  settings = {
    provider: 'offline'
  },
  busy = false;
const year = () => +$('year').value,
  metric = () => $('metric').value;
const color = s => colors[Object.keys(db.symbols).indexOf(s)];
const dot = s => '<i style="background:' + color(s) + '"></i>';
const find = (s, y) => db.series[y]?.find(r => r.symbol === s);
const num = (x, m) => x == null ? null : ratios.includes(m) ? x : x / 1e8;
const fmt = (x, m) => x == null ? '—' : num(x, m).toLocaleString('en-US', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2
}) + (ratios.includes(m) ? '%' : '');
const list = () => selected.map(s => find(s, year()) || {
  symbol: s
});
async function api(path, payload) {
  const response = await fetch('/api/' + path, payload ? {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify(payload)
  } : {});
  const body = await response.json();
  if (!response.ok) throw Error(body.error || '请求失败');
  return body;
}

function message(text, cls = '') {
  let el = document.createElement('div');
  el.className = 'msg ' + cls;
  el.textContent = text;
  $('chat').append(el);
  $('chat').scrollTop = $('chat').scrollHeight;
  return el;
}

function clearChat() {
  historyLog = [];
  $('chat').replaceChildren();
  message('选择公司和财年后，可以直接提问。\n例如「哪家公司的毛利率最高？」再追问「加入特斯拉」。');
}

function years(preferred) {
  let ys = Object.keys(db.series).sort().reverse();
  $('year').replaceChildren(...ys.map(y => new Option('FY ' + y, y)));
  $('year').value = ys.includes(String(preferred)) ? preferred : ys.find(y => db.series[y].length === Object.keys(db.symbols).length) || ys[0];
}

function render() {
  const y = year(),
    m = metric();
  $('companies').replaceChildren();
  for (const [s, name] of Object.entries(db.symbols)) {
    let el = document.createElement('button');
    el.setAttribute('aria-pressed', selected.includes(s));
    el.innerHTML = (selected.includes(s) ? dot(s) : '') + name + ' ' + s;
    el.onclick = () => {
      if (selected.includes(s) && selected.length === 1) return;
      selected = selected.includes(s) ? selected.filter(x => x !== s) : [...selected, s];
      render();
    };
    $('companies').append(el);
  }
  $('tabletitle').textContent = 'FY ' + y + ' 财务明细';
  $('body').innerHTML = list().map(r => '<tr><td>' + dot(r.symbol) + '<b>' + r.symbol + '</b></td>' + ['revenue', 'growth', 'margin', 'income', 'rd'].map(k => '<td class="' + (k === 'growth' && r[k] != null ? (r[k] < 0 ? 'neg' : 'pos') : '') + '">' + fmt(r[k], k) + '</td>').join('') + '</tr>').join('');
  $('note').textContent = '金额单位为亿美元。财年截止日：' + list().map(r => r.symbol + ' ' + (r.end || '暂无年报')).join('　');
  $('unit').textContent = db.metrics[m] + ' / ' + (ratios.includes(m) ? '%' : '亿美元');
  const xs = Object.keys(db.series).filter(t => t <= y).slice(-5);
  const data = selected.map(s => xs.map(t => num(find(s, t)?.[m], m)));
  const v = data.flat().filter(n => n != null);
  let lo = Math.min(0, ...v),
    hi = Math.max(0, ...v);
  if (hi === lo) hi = lo + 1;
  const X = i => xs.length === 1 ? 365 : 65 + i * 585 / (xs.length - 1),
    Y = n => 214 - (n - lo) * 188 / (hi - lo);
  let svg = '<svg viewBox="0 0 680 250" role="img" aria-label="财务趋势折线图">';
  for (let i = 0; i <= 4; i++) {
    let n = lo + i * (hi - lo) / 4,
      y0 = Y(n);
    svg += '<path d="M65 ' + y0 + ' H650" stroke="#e3ebee" stroke-dasharray="4 3"/><text text-anchor="end" x="56" y="' + (y0 + 4) + '">' + Number(n.toFixed(1)) + '</text>';
  }
  xs.forEach((t, i) => svg += '<text x="' + X(i) + '" y="239" text-anchor="middle">' + t + '</text>');
  selected.forEach((s, k) => {
    let last = null;
    data[k].forEach((n, i) => {
      if (n === null) {
        last = null;
        return
      }
      let pair = X(i) + ',' + Y(n);
      if (last) svg += '<path d="M' + last + ' L' + pair + '" stroke="' + color(s) + '" stroke-width="2.7"/>';
      svg += '<circle cx="' + X(i) + '" cy="' + Y(n) + '" r="4.7" fill="' + color(s) + '" stroke="white" stroke-width="1.6"><title>' + s + ' FY' + xs[i] + ' · ' + fmt(find(s, xs[i])[m], m) + '</title></circle>';
      last = pair;
    })
  });
  $('chart').innerHTML = v.length ? svg + '</svg>' : '暂无该指标，请切换财年或公司。';
  $('legend').innerHTML = selected.map(s => '<span>' + dot(s) + s + '</span>').join('');
}

function refs() {
  $('filings').replaceChildren();
  list().forEach(r => {
    const line = document.createElement('div');
    line.className = 'filing';
    line.textContent = r.symbol + ' ';
    if (r.url) {
      let a = document.createElement('a');
      a.href = r.url;
      a.rel = 'noopener noreferrer';
      a.target = '_blank';
      a.textContent = '10-K · ' + r.end;
      line.append(a);
    } else line.append('未收录');
    const btn = document.createElement('button');
    btn.textContent = '刷新 SEC';
    btn.onclick = async () => {
      btn.disabled = true;
      $('status').textContent = '正在读取 ' + r.symbol + ' 年报…';
      try {
        db = await api('refresh', {
          symbol: r.symbol
        });
        years(year());
        render();
        refs();
        $('status').textContent = '已更新 ' + r.symbol;
      } catch (e) {
        $('status').textContent = e.message
      } finally {
        btn.disabled = false
      }
    };
    line.append(btn);
    $('filings').append(line);
  });
}

function download(name, text, type) {
  const a = document.createElement('a');
  a.download = name;
  a.href = URL.createObjectURL(new Blob([text], {
    type
  }));
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1500);
}

function report(csv) {
  const sep = csv ? ',' : ' | ',
    keys = Object.keys(db.metrics);
  const header = ['代码', '截止日', ...Object.values(db.metrics), 'SEC 10-K', '上年 10-K'];
  const out = [header.join(sep)];
  if (!csv) out.push(header.map(() => '---').join(sep));
  for (const r of list()) {
    const prev = find(r.symbol, year() - 1);
    out.push([r.symbol, r.end || '—', ...keys.map(k => csv ? (num(r[k], k)?.toFixed(2) ?? '') : fmt(r[k], k)), r.url || '—', prev?.url || '—'].join(sep));
  }
  const name = 'FinSight-FY' + year();
  if (csv) return download(name + '.csv', '\uFEFF' + out.map((v, i) => i ? v : v.replace(/营收同比|毛利率|净利率|研发费用率/g, '$& (%)').replace(/营收,|净利润,|研发费用,/g, x => x.slice(0, -1) + ' (亿美元),')).join('\r\n'), 'text/csv');
  let notes = ['# FY' + year() + ' 企业财务对比', '数据来源：SEC EDGAR 年报，金额单位为亿美元。各公司财年不完全重合。', out.join('\n'), '## 对比摘要'];
  for (const k of ['revenue', 'growth', 'margin', 'net']) {
    const sorted = list().filter(r => r[k] != null).sort((a, b) => b[k] - a[k]);
    if (sorted.length) notes.push(db.metrics[k] + '（从高到低）：' + sorted.map(r => r.symbol + ' ' + fmt(r[k], k)).join('，'));
  }
  notes.push('## 口径', '同比 = 本年营收 / 上年营收 − 1。毛利率 = 毛利 / 营收。净利率 = 净利润 / 营收。研发费用率 = 研发费用 / 营收。缺失指标不参与排名，仅供研究。');
  download(name + '.md', notes.join('\n\n'), 'text/markdown');
}
async function ask(e) {
  e.preventDefault();
  let question = $('question').value.trim();
  if (!question || busy) return;
  busy = true;
  $('send').disabled = true;
  $('question').value = '';
  message(question, 'user');
  let wait = message('正在核对年报…');
  try {
    const a = await api('ask', {
      ...settings,
      question,
      year: year(),
      metric: metric(),
      symbols: selected,
      history: historyLog.slice(-4)
    });
    wait.remove();
    selected = a.symbols;
    $('year').value = a.year;
    $('metric').value = a.metric;
    render();
    message(a.text + (a.summary ? '\n\n模型解读 · ' + a.summary : ''));
    historyLog.push([question, a.text]);
  } catch (e) {
    wait.remove();
    message(e.message, 'error')
  } finally {
    busy = false;
    $('send').disabled = false
  }
}

function providerForm() {
  let p = $('provider').value,
    opt = db.providers[p];
  $('mlabel').hidden = !opt;
  $('klabel').hidden = !opt || p === 'ollama';
  $('key').value = '';
  $('modelname').value = p === settings.provider && settings.model ? settings.model : opt?.model || '';
  $('providerNote').textContent = !opt ? '无需网络即可使用内置年报数据。' : p === 'ollama' ? '需在本机运行支持工具调用的 Ollama 模型。' : (opt.enabled ? '已检测到服务器环境变量。' : '') + '密钥仅在当前页面内存中使用，刷新后清除。切换服务需重新输入。';
}
async function init() {
  db = await api('data');
  years();
  $('metric').replaceChildren(...Object.entries(db.metrics).map(([k, v]) => new Option(v, k)));
  $('year').onchange = $('metric').onchange = render;
  $('print').onclick = () => window.print();
  $('csv').onclick = () => report(true);
  $('export').onclick = () => report(false);
  $('sources').onclick = () => {
    refs();
    $('refs').showModal()
  };
  $('done').onclick = () => $('refs').close();
  $('model').onclick = () => {
    $('provider').value = settings.provider;
    providerForm();
    $('settings').showModal()
  };
  $('provider').onchange = providerForm;
  $('cancel').onclick = () => $('settings').close();
  $('settings').onclose = () => {
    $('key').value = ''
  };
  $('save').onclick = () => {
    let p = $('provider').value;
    settings = {
      provider: p,
      model: $('modelname').value.trim(),
      key: $('key').value.trim() || (p === settings.provider ? settings.key : '')
    };
    $('model').textContent = '● ' + (p === 'offline' ? '本地模式' : p) + '　⚙';
    $('mode').textContent = p === 'offline' ? '本地规则' : settings.model || p;
    $('settings').close();
    clearChat()
  };
  $('clear').onclick = clearChat;
  $('ask').onsubmit = ask;
  $('question').onkeydown = e => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      $('ask').requestSubmit()
    }
  };
  document.querySelectorAll('.prompts button').forEach(btn => btn.onclick = () => {
    $('question').value = btn.textContent;
    $('ask').requestSubmit()
  });
  $('mode').textContent = '本地规则';
  clearChat();
  render();
}
init().catch(() => message('数据加载失败，请从本机 Python 服务打开。', 'error'));
