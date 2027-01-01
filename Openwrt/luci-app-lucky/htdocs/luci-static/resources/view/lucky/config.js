'use strict';
'require form';
'require poll';
'require rpc';
'require uci';
'require view';
'require fs';

const zh = {
    'Collecting data...': '收集数据...',
    'Service Status': '服务状态',
    'Basic Settings': '基本设置',
    'Enable': '启用',
    'Set the Lucky access port': '设置访问端口',
    'Config Directory': '配置目录',
    'Set the Lucky configuration directory, eg:/etc/lucky': '设置 Lucky 配置目录，如：/etc/lucky',
    'Config directory must be an absolute path': '配置目录必须为绝对路径',
    'Safe entrance': '安全入口',
    'Port must be between 1 and 65535': '端口范围1-65535之间',
    'Open Web Interface': '打开WEB界面',
    'RUNNING': '运行中',
    'NOT RUNNING': '未运行',
    'Username and password reset successfully to 666': '重置用户名和密码为666',
    'SUCCESS:': '执行完成：',
    'ResetUser': '重置用户密码',
    'Reset account and password to initial values': '重置帐号和密码为初始值',
    'Set an installation access path, eg:admin': '设置一个安装访问路径，如：admin',
    'Safe entrance must not start with /': '安全入口不要带 /，直接填路径名',
    'Restart': '重启',
    'Stop': '停止',
    'Allow Internet Access': '外网访问',
    'WAN switch for the admin panel (core v3+ only)': '后台外网访问开关（仅核心 v3 以上支持）',
};
const _ = (s) => zh[s] || s;
const secPad = '24px', rowPad = '8px', rowH = '52px', colW = 'clamp(56px,8vw,110px)';
const headStyle = 'padding:0 0 0 ' + rowPad + ';margin:0 0 ' + rowPad;
let luckyVersion = 'Unknown', actions = null;

async function checkProcess() {
    const res = await L.resolveDefault(fs.exec('/bin/pidof', ['/usr/bin/lucky']), {});
    return res.code === 0 ? { running: true, pid: (res.stdout || '').trim() } : { running: false };
}

const getLuckyInfo = rpc.declare({ object: 'luci.lucky', method: 'get_Info', expect: { 'Info': {} } });

function renderStatus(info, webport, safe_url) {
    const isRunning = info.running;
    const color = isRunning ? 'green' : 'red';
    const icon = isRunning ? '✓' : '✗';
    const statusText = isRunning ? _('RUNNING') : _('NOT RUNNING');
    let html = String.format('<em><span style="color:%s">%s <strong>%s - %s</strong></span></em>',
        color, icon, 'Lucky', statusText);
    if (isRunning && info.pid)
        html += String.format('<em> - <strong>PID: %s</strong></em>', info.pid);
    let buttons = '';
    if (isRunning) {
        const safe = safe_url.trim();
        let url = String.format('http://%s:%s/', window.location.hostname, webport);
        if (safe !== '') {
            let path = safe;
            while (path.charAt(0) === '/') path = path.slice(1);
            while (path.charAt(path.length - 1) === '/') path = path.slice(0, -1);
            url += path + '/';
        }
        buttons += String.format('<input class="cbi-button cbi-button-reload" type="button" value="%s" onclick="window.open(\'%s\')">',
            _('Open Web Interface'), url);
    }
    buttons += String.format('<input class="cbi-button cbi-button-apply" type="button" data-action="restart" value="%s">', _('Restart'));
    buttons += String.format('<input class="cbi-button cbi-button-remove" type="button" data-action="stop" value="%s"%s>',
        _('Stop'), isRunning ? '' : ' disabled');
    return String.format('<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;min-width:0">' +
        '<span style="min-width:0;overflow:hidden">%s</span>' +
        '<span style="display:inline-flex;gap:8px;flex-wrap:wrap;justify-content:flex-end">%s</span></div>', html, buttons);
}

function refreshStatus() {
    return checkProcess().then(function(info) {
        const el = document.getElementById('service_status');
        if (el) el.innerHTML = renderStatus(info,
            uci.get('lucky', 'main', 'port') || '16601',
            uci.get('lucky', 'main', 'safe_path') || '');
    }).catch(function(err) { console.error('Poll error:', err); });
}

function layoutBasic(node) {
    const row = node.querySelector('#cbi-lucky-main-_newpassword');
    if (!row) return;
    const box = row.parentNode, sec = box.parentNode;
    if (!document.getElementById('lucky-basic-mobile'))
        document.head.appendChild(E('style', { id: 'lucky-basic-mobile' },
            '@media (max-width:700px){' +
            '#cbi-lucky-main:not(.cbi-section){grid-template-columns:minmax(0,1fr)!important}' +
            '#cbi-lucky-main:not(.cbi-section)>.cbi-value{grid-row:auto!important;grid-column:auto!important}' +
            '#cbi-lucky-main:not(.cbi-section) .cbi-value-title{white-space:nowrap;flex:0 0 auto!important}}'));
    const bar = node.querySelector('#lucky_service');
    if (bar) sec.insertBefore(bar, sec.firstChild);
    if (sec.classList.contains('cbi-section')) {
        sec.style.padding = secPad;
        for (const h3 of sec.querySelectorAll(':scope > h3')) h3.style.cssText = headStyle;
    }
    box.style.display = 'grid';
    box.style.gridTemplateColumns = 'minmax(0,1fr) minmax(0,1fr)';
    box.style.gap = '0 ' + secPad;
    box.style.padding = '0';
    const slots = [['enabled', 1, 1], ['allowwan', 1, 2], ['port', 2, 1],
                   ['configdir', 2, 2], ['safe_path', 3, 1], ['_newpassword', 3, 2]];
    for (const el of box.children) {
        el.style.display = 'flex';
        el.style.alignItems = 'center';
        el.style.flexWrap = 'wrap';
        el.style.gap = rowPad;
        el.style.padding = rowPad;
        el.style.boxSizing = 'border-box';
        el.style.minHeight = rowH;
        const label = el.querySelector('.cbi-value-title');
        if (label) {
            label.style.flex = '0 1 ' + colW;
            label.style.minWidth = '0';
            for (const inp of el.querySelectorAll('input')) {
                inp.style.minWidth = '0';
                inp.style.maxWidth = '100%';
            }
            label.style.padding = '0';
            label.style.textAlign = 'left';
        }
        const field = el.querySelector('.cbi-value-field');
        if (field) {
            field.style.flex = '1 1 auto';
            field.style.minWidth = '0';
            field.style.display = 'flex';
            field.style.alignItems = 'center';
            field.style.flexWrap = 'wrap';
            field.style.gap = rowPad;
            const desc = field.querySelector('.cbi-value-description');
            if (desc) { desc.style.flex = '1 1 auto'; desc.style.minWidth = '0'; }
        }
        const slot = slots.find(x => el.id === 'cbi-lucky-main-' + x[0]);
        if (slot) { el.style.gridRow = slot[1]; el.style.gridColumn = slot[2]; }
    }
}

function hoist(node, n) {
    const row = node.querySelector('#cbi-lucky-main-_newpassword');
    if (!row) return;
    if (!actions) actions = document.querySelector('.cbi-page-actions');
    if (!actions) { if (n > 0) setTimeout(() => hoist(node, n - 1), 100); return; }
    actions.style.marginLeft = 'auto';
    actions.style.marginRight = '-' + rowPad;
    actions.style.textAlign = 'right';
    row.appendChild(actions);
}

return view.extend({
    load: async function() {
        const [, info] = await Promise.all([uci.load('lucky'), L.resolveDefault(getLuckyInfo(), {})]);
        luckyVersion = info.Version || info.version || 'Unknown';
    },
    render: function() {
        let s, o;
        const handleAction = function(ev) {
            const action = ev.target && ev.target.getAttribute ? ev.target.getAttribute('data-action') : null;
            if (action !== 'restart' && action !== 'stop') return;
            ev.target.disabled = true;
            fs.exec('/etc/init.d/lucky', [action])
                .catch(err => console.error('Lucky action failed:', err))
                .then(refreshStatus);
        };
        const m = new form.Map('lucky', 'Lucky');
        s = m.section(form.TypedSection);
        s.render = function() {
            poll.add(refreshStatus, 5);
            const bar = E('div', { 'id': 'lucky_service', 'style': 'margin-bottom:' + secPad }, [
                E('h3', { 'style': headStyle }, _('Service Status')),
                E('div', { id: 'service_status', 'style': 'padding-left:' + rowPad }, E('p', {}, _('Collecting data...')))
            ]);
            bar.addEventListener('click', handleAction);
            return bar;
        };
        s = m.section(form.NamedSection, 'main', 'lucky');
        s.title = _('Basic Settings');
        o = s.option(form.Flag, 'enabled', _('Enable'));
        o.default = o.enabled;
        o.rmempty = false;
        o = s.option(form.Value, 'port', _('Set the Lucky access port'));
        o.default = '16601';
        o.rmempty = false;
        o.datatype = 'port';
        o.validate = function(section_id, value) {
            if (value < 1 || value > 65535) return _('Port must be between 1 and 65535');
            return true;
        };
        o = s.option(form.Value, 'configdir', _('Config Directory'),
                _('Set the Lucky configuration directory, eg:/etc/lucky'));
        o.default = '/etc/lucky';
        o.rmempty = false;
        o.validate = function(section_id, value) {
            if (value && value.charAt(0) !== '/') return _('Config directory must be an absolute path');
            return true;
        };
        o = s.option(form.Value, 'safe_path', _('Safe entrance'), _('Set an installation access path, eg:admin'));
        o.rmempty = true;
        o.validate = function(section_id, value) {
            if (value && value.charAt(0) === '/') return _('Safe entrance must not start with /');
            return true;
        };
        if (parseInt(luckyVersion, 10) >= 3) {
            o = s.option(form.Flag, 'allowwan', _('Allow Internet Access'),
                    _('WAN switch for the admin panel (core v3+ only)'));
            o.rmempty = false;
        }
        o = s.option(form.Button, '_newpassword', _('ResetUser'),
                _('Reset account and password to initial values'));
        o.inputtitle = _('ResetUser');
        o.inputstyle = 'apply';
        o.onclick = async function() {
            const res = await L.resolveDefault(fs.exec('/usr/bin/lucky',
                ['-rResetUser', '-cd', uci.get('lucky', 'main', 'configdir') || '/etc/lucky']), {});
            if (res.code === 0)
                alert(_('SUCCESS:') + '\n' + _('Username and password reset successfully to 666'));
        };
        const renderContents = m.renderContents.bind(m);
        m.renderContents = function() {
            return renderContents().then(function(node) { layoutBasic(node); hoist(node, 10); return node; });
        };
        return m.render();
    }
});
