'use strict';
'require view';
'require dom';
'require form';
'require poll';
'require rpc';
'require uci';
'require ui';

var callInfo = rpc.declare({ object: 'luci.gately', method: 'get_Info', expect: { '': {} } });
var callAction = rpc.declare({ object: 'luci.gately', method: 'action', params: [ 'name' ], expect: { '': {} } });
var DEFAULT_PORT = '16680';

function adminURL(info) {
	var p = String(info.SafePathUci || info.SafePath || '').trim();
	if (p && p.charAt(0) !== '/') p = '/' + p;
	while (p.charAt(p.length - 1) === '/') p = p.slice(0, -1);
	return 'http://' + window.location.hostname + ':' + (info.Port || DEFAULT_PORT) + p;
}

function statusLine(info) {
	return E('em', {}, [ E('span', { 'style': info.Running ? 'color:green' : 'color:red' }, [
		info.Running ? '✓ Gately - 运行中' + (info.Pid ? ' - PID:' + info.Pid : '') : '✗ Gately - 未运行'
	] ) ]);
}

function serviceButtons(info) {
	var running = !!info.Running, list = [];
	if (running)
		list.push(E('button', {
			'class': 'btn cbi-button cbi-button-reload',
			'click': function() { window.open(adminURL(info), '_blank', 'noreferrer'); }
		}, '打开WEB界面'));
	function add(name, label, cls) {
		list.push(E('button', { 'class': 'btn cbi-button ' + cls, 'data-action': name }, label));
	}
	add(running ? 'restart' : 'start', running ? '重启' : '启动', 'cbi-button-apply');
	if (running) add('stop', '停止', 'cbi-button-remove');
	return list;
}

function bindButtons(node) {
	node.querySelectorAll('button[data-action]').forEach(function(btn) {
		btn.onclick = function() {
			return callAction(btn.getAttribute('data-action')).then(function(res) {
				if (res.code) ui.addNotification(null, E('p', [ '操作失败（退出码 ' + res.code + '）' ]), 'error');
				return new Promise(function(r) { window.setTimeout(r, 1000); });
			}).then(refresh);
		};
	});
}

function refresh() {
	return callInfo().then(function(info) {
		var node = document.getElementById('gately_service');
		if (!node) return;
		dom.content(node, [
			E('div', {}, [ statusLine(info) ]),
			E('div', { 'class': 'cbi-page-actions' }, serviceButtons(info))
		]);
		bindButtons(node);
	});
}

document.head.appendChild(E('style', {},
	'@media (max-width:700px){#gately_service .cbi-page-actions{display:flex;flex-wrap:wrap;gap:8px}' +
	'.cbi-section .cbi-value{grid-template-columns:minmax(0,1fr)!important}}'));

return view.extend({
	load: function() { return uci.load('gately'); },
	render: function() {
		var m, s, o;
		m = new form.Map('gately', 'Gately', '这里只做服务管理与基础设置，业务功能请打开 Gately 管理界面配置。');
		s = m.section(form.NamedSection, 'main', 'gately', '基本设置');
		s.anonymous = true;
		s.addremove = false;

		o = s.option(form.Value, 'port', '管理端口', '留空则使用全局监听地址（端口 ' + DEFAULT_PORT + '）');
		o.datatype = 'range(1,65535)';
		o.placeholder = DEFAULT_PORT;
		o.rmempty = true;

		o = s.option(form.Value, 'safe_path', '安全入口', '填路径名，不要带 /，如 entry；留空则沿用全局设置');
		o.placeholder = 'entry';
		o.rmempty = true;
		o.validate = function(section_id, value) {
			return String(value || '').charAt(0) === '/' ? '安全入口不要带 /，直接填路径名' : true;
		};

		o = s.option(form.Value, 'configdir', '配置目录', '需与启动参数 -c 一致');
		o.default = '/etc/gately';
		o.rmempty = true;

		o = s.option(form.Button, '_reset_password', '重置密码', '恢复默认 gately.cn，所有已登录会话失效，登录后请尽快修改。');
		o.inputstyle = 'negative';
		o.onclick = function() {
			if (!window.confirm('确定重置管理员密码？重置后默认密码为 gately.cn，所有已登录会话将失效。')) return;
			return callAction('reset-password').then(function(res) {
				ui.addNotification(null, E('p', [ res.code
					? '重置失败：' + (res.output || ('退出码 ' + res.code))
					: '已重置为默认密码 admin / gately.cn，请登录后尽快修改密码。' ]), res.code ? 'error' : 'info');
			});
		};

		poll.add(refresh, 5);
		return m.render().then(function(mapNode) {
			var bar = E('div', { 'class': 'cbi-section' }, [
				E('h3', {}, [ '服务状态' ]),
				E('div', { 'id': 'gately_service' }),
				E('div', { 'class': 'cbi-section-descr' }, [ '默认账号 admin / gately.cn（首次登录强制改密）' ])
			]);
			mapNode.insertBefore(bar, mapNode.querySelector('.cbi-section'));
			return refresh().then(function() { return mapNode; });
		});
	}
});
