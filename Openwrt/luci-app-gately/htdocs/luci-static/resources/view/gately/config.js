'use strict';
'require form';
'require poll';
'require rpc';
'require uci';
'require view';
'require ui';

var callInfo = rpc.declare({ object: 'luci.gately', method: 'get_Info', expect: { '': {} } });
var callAction = rpc.declare({ object: 'luci.gately', method: 'action', params: [ 'name' ], expect: { '': {} } });
var DEFAULT_PORT = '16680';
var secPad = '24px', rowPad = '8px', rowH = '52px', colW = 'clamp(56px,8vw,110px)';
var headStyle = 'padding:0 0 0 ' + rowPad + ';margin:0 0 ' + rowPad;
var actions = null;

function adminURL(info) {
	var p = String(info.SafePathUci || info.SafePath || '').trim();
	if (p && p.charAt(0) !== '/') p = '/' + p;
	while (p.charAt(p.length - 1) === '/') p = p.slice(0, -1);
	return 'http://' + window.location.hostname + ':' + (info.Port || DEFAULT_PORT) + p;
}

function renderStatus(info) {
	var running = !!info.Running;
	var color = running ? 'green' : 'red';
	var icon = running ? '✓' : '✗';
	var text = running ? '运行中' : '未运行';
	var html = String.format('<em><span style="color:%s">%s <strong>%s - %s</strong></span></em>',
		color, icon, 'Gately', text);
	if (running && info.Pid)
		html += String.format('<em> - <strong>PID: %s</strong></em>', info.Pid);
	var buttons = '';
	if (running)
		buttons += String.format('<input class="cbi-button cbi-button-reload" type="button" value="%s" onclick="window.open(\'%s\')">',
			'打开WEB界面', adminURL(info));
	buttons += String.format('<input class="cbi-button cbi-button-apply" type="button" data-action="restart" value="%s">', '重启');
	buttons += String.format('<input class="cbi-button cbi-button-remove" type="button" data-action="stop" value="%s"%s>',
		'停止', running ? '' : ' disabled');
	return String.format('<div style="display:flex;align-items:center;justify-content:space-between;gap:8px;min-width:0">' +
		'<span style="min-width:0;overflow:hidden">%s</span>' +
		'<span style="display:inline-flex;gap:8px;flex-wrap:wrap;justify-content:flex-end">%s</span></div>', html, buttons);
}

function refreshStatus() {
	return callInfo().then(function(info) {
		var el = document.getElementById('service_status');
		if (el) el.innerHTML = renderStatus(info);
	}).catch(function(err) { console.error('Poll error:', err); });
}

function handleAction(ev) {
	var action = ev.target && ev.target.getAttribute ? ev.target.getAttribute('data-action') : null;
	if (action !== 'restart' && action !== 'stop') return;
	ev.target.disabled = true;
	return callAction(action).then(function(res) {
		if (res.code) ui.addNotification(null, E('p', [ '操作失败（退出码 ' + res.code + '）' ]), 'error');
		return new Promise(function(r) { window.setTimeout(r, 1000); });
	}).then(refreshStatus);
}

function layoutBasic(node) {
	var row = node.querySelector('#cbi-gately-main-_reset_password');
	if (!row) return;
	var box = row.parentNode, sec = box.parentNode;
	if (!document.getElementById('gately-basic-mobile'))
		document.head.appendChild(E('style', { id: 'gately-basic-mobile' },
			'@media (max-width:700px){' +
			'#cbi-gately-main:not(.cbi-section){grid-template-columns:minmax(0,1fr)!important}' +
			'#cbi-gately-main:not(.cbi-section)>.cbi-value{grid-row:auto!important;grid-column:auto!important}' +
			'#cbi-gately-main:not(.cbi-section) .cbi-value-title{white-space:nowrap;flex:0 0 auto!important}}'));
	var bar = node.querySelector('#gately_service');
	if (bar) sec.insertBefore(bar, sec.firstChild);
	if (sec.classList.contains('cbi-section')) {
		sec.style.padding = secPad;
		for (var h3 of sec.querySelectorAll(':scope > h3')) h3.style.cssText = headStyle;
	}
	box.style.display = 'grid';
	box.style.gridTemplateColumns = 'minmax(0,1fr) minmax(0,1fr)';
	box.style.gap = '0 ' + secPad;
	box.style.padding = '0';
	var slots = [['enabled', 1, 1], ['port', 2, 1], ['configdir', 2, 2],
	             ['safe_path', 3, 1], ['_reset_password', 3, 2]];
	for (var el of box.children) {
		el.style.display = 'flex';
		el.style.alignItems = 'center';
		el.style.flexWrap = 'wrap';
		el.style.gap = rowPad;
		el.style.padding = rowPad;
		el.style.boxSizing = 'border-box';
		el.style.minHeight = rowH;
		var label = el.querySelector('.cbi-value-title');
		if (label) {
			label.style.flex = '0 1 ' + colW;
			label.style.minWidth = '0';
			for (var inp of el.querySelectorAll('input')) {
				inp.style.minWidth = '0';
				inp.style.maxWidth = '100%';
			}
			label.style.padding = '0';
			label.style.textAlign = 'left';
		}
		var field = el.querySelector('.cbi-value-field');
		if (field) {
			field.style.flex = '1 1 auto';
			field.style.minWidth = '0';
			field.style.display = 'flex';
			field.style.alignItems = 'center';
			field.style.flexWrap = 'wrap';
			field.style.gap = rowPad;
			var desc = field.querySelector('.cbi-value-description');
			if (desc) { desc.style.flex = '1 1 auto'; desc.style.minWidth = '0'; }
		}
		var slot = slots.find(function(x) { return el.id === 'cbi-gately-main-' + x[0]; });
		if (slot) { el.style.gridRow = slot[1]; el.style.gridColumn = slot[2]; }
	}
}

function hoist(node, n) {
	var row = node.querySelector('#cbi-gately-main-_reset_password');
	if (!row) return;
	if (!actions) actions = document.querySelector('.cbi-page-actions');
	if (!actions) { if (n > 0) setTimeout(function() { hoist(node, n - 1); }, 100); return; }
	actions.style.marginLeft = 'auto';
	actions.style.marginRight = '-' + rowPad;
	actions.style.textAlign = 'right';
	row.appendChild(actions);
}

return view.extend({
	load: function() { return uci.load('gately'); },
	render: function() {
		var s, o;
		var m = new form.Map('gately', 'Gately');
		s = m.section(form.TypedSection);
		s.render = function() {
			poll.add(refreshStatus, 5);
			var bar = E('div', { 'id': 'gately_service', 'style': 'margin-bottom:' + secPad }, [
				E('h3', { 'style': headStyle }, '服务状态'),
				E('div', { id: 'service_status', 'style': 'padding-left:' + rowPad }, E('p', {}, '收集数据...'))
			]);
			bar.addEventListener('click', handleAction);
			return bar;
		};
		s = m.section(form.NamedSection, 'main', 'gately');
		s.title = '基本设置';
		o = s.option(form.Flag, 'enabled', '启用');
		o.default = o.enabled;
		o.rmempty = false;
		o = s.option(form.Value, 'port', '设置访问端口');
		o.default = DEFAULT_PORT;
		o.rmempty = false;
		o.datatype = 'port';
		o.validate = function(section_id, value) {
			if (value < 1 || value > 65535) return '端口范围1-65535之间';
			return true;
		};
		o = s.option(form.Value, 'configdir', '配置目录', '设置 Gately 配置目录，如：/etc/gately');
		o.default = '/etc/gately';
		o.rmempty = false;
		o.validate = function(section_id, value) {
			if (value && value.charAt(0) !== '/') return '配置目录必须为绝对路径';
			return true;
		};
		o = s.option(form.Value, 'safe_path', '安全入口', '设置一个安装访问路径，如：admin');
		o.rmempty = true;
		o.validate = function(section_id, value) {
			if (value && value.charAt(0) === '/') return '安全入口不要带 /，直接填路径名';
			return true;
		};
		o = s.option(form.Button, '_reset_password', '重置用户密码', '重置帐号和密码为初始值');
		o.inputtitle = '重置用户密码';
		o.inputstyle = 'apply';
		o.onclick = function() {
			return callAction('reset-password').then(function(res) {
				ui.addNotification(null, E('p', [ res.code
					? '重置失败：' + (res.output || ('退出码 ' + res.code))
					: '已重置为初始账号和密码，请登录后尽快修改。' ]), res.code ? 'error' : 'info');
			});
		};
		var renderContents = m.renderContents.bind(m);
		m.renderContents = function() {
			return renderContents().then(function(node) {
				layoutBasic(node); hoist(node, 10);
				return refreshStatus().then(function() { return node; });
			});
		};
		return m.render();
	}
});
