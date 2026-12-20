/* Sahl HR interface. Plain JS, no build step: served from /assets/sahl_hr/sahl/. */
(function () {
	"use strict";

	// ------------------------------------------------------------ helpers
	const $ = (sel, root = document) => root.querySelector(sel);
	const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
	const main = $("#main");
	// CSRF token from the page (no inline script: the page's CSP allows none).
	window.SAHL = window.SAHL || { csrf: ($('meta[name="sahl-csrf"]') || {}).content || "" };
	document.addEventListener("click", (e) => { if (e.target.closest("[data-print]")) window.print(); });
	const side = $("#side");

	function esc(v) {
		return String(v == null ? "" : v)
			.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
			.replace(/"/g, "&quot;").replace(/'/g, "&#39;");
	}
	function fmt(n, digits = 2) {
		const x = Number(n || 0);
		return x.toLocaleString("en-US", { minimumFractionDigits: 0, maximumFractionDigits: digits });
	}
	const num = (v) => { const n = parseFloat(String(v == null ? "" : v).replace(/,/g, "")); return isNaN(n) ? 0 : n; };
	const money = (n) => `<span class="num">${fmt(n)}</span>`;
	const AR_DATE = new Intl.DateTimeFormat("ar-SA-u-ca-gregory-nu-latn", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
	const AR_MONTH = new Intl.DateTimeFormat("ar-SA-u-ca-gregory-nu-latn", { month: "long", year: "numeric" });
	const AR_DOW = new Intl.DateTimeFormat("ar-SA-u-ca-gregory-nu-latn", { weekday: "long" });
	const d = (s) => new Date(String(s).slice(0, 10) + "T00:00:00");
	const iso = (dt) => `${dt.getFullYear()}-${String(dt.getMonth() + 1).padStart(2, "0")}-${String(dt.getDate()).padStart(2, "0")}`;
	const addDays = (s, n) => { const x = d(s); x.setDate(x.getDate() + n); return iso(x); };

	const STATUS = {
		Present: ["حاضر", "blue"], Absent: ["غائب", "red"], "On Leave": ["إجازة", "violet"],
		"Half Day": ["نصف يوم", "violet"], "Work From Home": ["عن بُعد", "blue"], Unmarked: ["لم يُسجَّل", ""], Late: ["متأخر", ""],
	};
	const GROUP = { "Saudi - Old": "سعودي (نظام قديم)", "Saudi - New": "سعودي (نظام جديد)", "Non-Saudi": "غير سعودي" };
	const CATEGORY = { staff: "موظف إداري", worker: "عامل" };
	const pill = (text, cls = "") => `<span class="pill ${cls}">${esc(text)}</span>`;

	let toastTimer;
	function toast(msg, error = false, ms = 4000) {
		const t = $("#toast");
		t.textContent = msg;
		t.className = "toast show" + (error ? " error" : "");
		clearTimeout(toastTimer);
		toastTimer = setTimeout(() => (t.className = "toast"), ms);
	}

	// Text of an HTML string, parsed inert (no images load, no handlers run).
	const textOf = (h) => new DOMParser().parseFromString(String(h || ""), "text/html").body.textContent || "";

	function serverMessage(body) {
		try {
			if (body._server_messages) {
				const msgs = JSON.parse(body._server_messages).map((m) => { try { return JSON.parse(m).message; } catch (e) { return m; } });
				return textOf(msgs.join(" — "));
			}
		} catch (e) { /* fall through */ }
		if (body.exception) return String(body.exception).split(":").slice(1).join(":").trim() || body.exception;
		return "حدث خطأ غير متوقع";
	}

	async function api(method, args = {}, post = false) {
		const url = "/api/method/sahl_hr.api." + method;
		const opts = { headers: { Accept: "application/json", "X-Frappe-CSRF-Token": window.SAHL.csrf }, credentials: "same-origin" };
		let full = url;
		if (post) {
			opts.method = "POST";
			opts.headers["Content-Type"] = "application/json";
			opts.body = JSON.stringify(args);
		} else {
			const q = new URLSearchParams();
			Object.entries(args).forEach(([k, v]) => { if (v !== undefined && v !== null && v !== "") q.set(k, v); });
			full = url + (q.toString() ? "?" + q : "");
		}
		const res = await fetch(full, opts);
		let body = {};
		try { body = await res.json(); } catch (e) { /* not json */ }
		if (res.status === 403 && /login/i.test(JSON.stringify(body))) { location.href = "/login?redirect-to=/sahl"; }
		if (!res.ok) throw new Error(serverMessage(body));
		return body.message;
	}

	// -------------------------------------------------------------- state
	const S = { boot: null, company: null, counts: { pending: null, alerts: null } };

	const NAV = [
		["", "الرئيسية"], ["requests", "الطلبات", "pending"], ["employees", "الموظفون"],
		["contracts", "العقود"], ["leaves/year", "أرصدة الإجازات"], ["attendance", "الحضور"], ["payroll", "الرواتب"], ["gosi", "التأمينات"], ["eos", "نهاية الخدمة"], ["letters", "الخطابات"], ["reports", "التقارير"], ["alerts", "التنبيهات", "alerts"], ["settings", "الإعدادات"],
	];

	// Sections each page needs (any one of them); the server checks the same.
	const NEED = {
		requests: ["leaves", "advances"], contracts: ["manager"], "leaves/year": ["leaves"], attendance: ["attendance"],
		payroll: ["payroll"], "payroll/groups": ["payroll"], gosi: ["payroll"], slip: ["payroll"], settings: ["manager"],
		"employees/new": ["manager"], "leaves/new": ["leaves"], "advances/new": ["advances"], "reports/leaves": ["leaves"], "reports/financial": ["payroll"], "reports/attendance": ["attendance"], eos: ["payroll"], "eos/calc": ["payroll"],
		letters: ["letters"], "letters/new": ["letters"], letter: ["letters"], "letters/template": ["manager"], "letters/titles": ["manager"], leave: ["leaves"],
	};
	const A = (k) => !!((S.boot && S.boot.access) || {})[k];
	const CAN = (k) => !!((S.boot && S.boot.can) || {})[k];
	const opens = (path) => { const n = NEED[path]; return !n || n.some(A); };

	function route() {
		const h = location.hash.replace(/^#\/?/, "");
		const [path, query] = h.split("?");
		return { path: path || "", params: new URLSearchParams(query || "") };
	}

	function renderSide() {
		const b = S.boot;
		const cur = route().path.split("/")[0];
		side.innerHTML = `
			<div class="me">
				<div class="avatar" aria-hidden="true">${esc(b.user.initial)}</div>
				<div class="who">${esc(b.user.name)}</div>
				<div class="sub">الموارد البشرية</div>
			</div>
			<div class="stats3">
				<div><b class="num">${S.counts.active == null ? "—" : fmt(S.counts.active)}</b><span>موظف</span></div>
				<div><b class="num">${S.counts.pending == null ? "—" : fmt(S.counts.pending)}</b><span>طلب معلّق</span></div>
				<div><b class="num">${S.counts.alerts == null ? "—" : fmt(S.counts.alerts)}</b><span>تنبيه</span></div>
			</div>
			${b.companies.length > 1 ? `<label class="company"><span class="sr" style="font-size:12px;color:var(--muted)">الشركة</span>
				<select id="company">${b.companies.map((c) => `<option ${c === S.company ? "selected" : ""}>${esc(c)}</option>`).join("")}</select></label>` : ""}
			<nav class="nav" aria-label="القائمة الرئيسية">
				${NAV.filter(([id]) => opens(id)).map(([id, label, badge]) => {
					const n = badge ? S.counts[badge] : null;
					return `<a href="#/${id}" ${cur === id.split("/")[0] ? 'aria-current="page"' : ""}><span class="dot"></span><span>${label}</span>${n ? `<span class="badge num">${fmt(n)}</span>` : ""}</a>`;
				}).join("")}
			</nav>
			<div class="foot">الحسابات تتم بمحرك سهل حسب نظام العمل السعودي.</div>`;
		const sel = $("#company");
		if (sel) sel.onchange = () => { S.company = sel.value; localStorage.setItem("sahl.company", S.company); show(); };
	}

	// ---------------------------------------------------------------- home
	async function viewHome() {
		const x = await api("dashboard", { company: S.company });
		S.counts = { active: x.active, pending: x.pending, alerts: x.alert_count };
		renderSide();
		const t = x.today;
		const marked = t.present + t.on_leave + t.absent;
		const total = x.active || 1;
		const pct = (n) => (n / total) * 100;
		const p1 = pct(t.present - t.late), p2 = p1 + pct(t.late), p3 = p2 + pct(t.on_leave), p4 = p3 + pct(t.absent);
		const maxWeek = Math.max(1, ...x.week.map((w) => w.present));
		const hour = new Date().getHours();
		return `
		<div class="head">
			<div><h1>${hour < 12 ? "صباح الخير" : "مساء الخير"}</h1><p>${esc(AR_DATE.format(d(S.boot.today)))} — ملخص اليوم</p></div>
			<div class="actions">
				${A("manager") ? `<a class="btn primary" href="#/employees/new">+ إضافة موظف</a>` : ""}
				${opens("requests") ? `<a class="btn" href="#/requests">الطلبات المعلّقة (<span class="num">${fmt(x.pending)}</span>)</a>` : ""}
			</div>
		</div>
		<div class="grid kpi">
			<a class="kpi-card k-blue" href="#/attendance?status=Present"><div class="l">الحاضرون اليوم</div><div class="v num">${fmt(t.present)}</div><div class="s">من ${fmt(x.active)} موظفاً</div></a>
			<a class="kpi-card k-violet" href="#/attendance?status=On%20Leave"><div class="l">في إجازة</div><div class="v num">${fmt(t.on_leave)}</div><div class="s">${t.sick ? `منها ${fmt(t.sick)} مرضية` : "لا إجازات مرضية"}</div></a>
			<a class="kpi-card k-red" href="#/attendance?status=Absent"><div class="l">غياب</div><div class="v num">${fmt(t.absent)}</div><div class="s">${fmt(t.unmarked)} لم يُسجَّل حضورهم بعد</div></a>
			<a class="kpi-card k-ink" href="#/attendance?status=Late"><div class="l">متأخرون أو خروج مبكر</div><div class="v num">${fmt(t.late)}</div><div class="s">ربع يوم لكل حالة</div></a>
		</div>
		<div class="grid three">
			<section class="card">
				<h2>حالة الحضور اليوم</h2><p class="sub">سُجّل حضور <span class="num">${fmt(marked)}</span> من <span class="num">${fmt(x.active)}</span> حتى الآن</p>
				<div class="donut-wrap">
					<div class="donut" role="img" aria-label="حاضر ${fmt(t.present)}، إجازة ${fmt(t.on_leave)}، غائب ${fmt(t.absent)}، لم يُسجَّل ${fmt(t.unmarked)}"
						style="background: conic-gradient(var(--brand) 0 ${p1}%, var(--grey) ${p1}% ${p2}%, var(--violet) ${p2}% ${p3}%, var(--red) ${p3}% ${p4}%, #E4E6F3 ${p4}% 100%)">
						<div class="hole"><b class="num">${fmt(marked ? Math.round((t.present / marked) * 100) : 0)}%</b><span>حضور المسجَّلين</span></div>
					</div>
					<div class="legend">
						<div><i style="background:var(--brand)"></i><span>حاضر</span><b class="num">${fmt(t.present - t.late)}</b></div>
						<div><i style="background:var(--grey)"></i><span>متأخر</span><b class="num">${fmt(t.late)}</b></div>
						<div><i style="background:var(--violet)"></i><span>إجازة</span><b class="num">${fmt(t.on_leave)}</b></div>
						<div><i style="background:var(--red)"></i><span>غائب</span><b class="num">${fmt(t.absent)}</b></div>
						<div><i style="background:#E4E6F3"></i><span>لم يُسجَّل</span><b class="num">${fmt(t.unmarked)}</b></div>
					</div>
				</div>
			</section>
			<section class="card">
				<h2>الحضور آخر 7 أيام</h2><p class="sub">عدد الحاضرين يومياً</p>
				<div class="bars">
					${x.week.map((w, i) => `<div class="b ${i === x.week.length - 1 ? "today" : ""}">
						<small class="num">${fmt(w.present)}</small>
						<i style="height:${Math.max(4, Math.round((w.present / maxWeek) * 110))}px"></i>
						<span>${esc(AR_DOW.format(d(w.date)).replace("ال", ""))}</span></div>`).join("")}
				</div>
			</section>
			<section class="card">
				<h2 style="margin-bottom:12px">تنبيهات تحتاج إجراء</h2>
				<div class="alert-list">
					${x.alerts.length ? x.alerts.map((a) => `<a class="alert ${a.level}" href="#/alerts?kind=${a.kind}">
						<span class="dot"></span><div style="flex:1;min-width:0"><div class="t">${esc(a.title)}</div><div class="s">${esc(a.detail)}</div></div>
						<span class="count num">${fmt(a.count)}</span></a>`).join("") : `<div class="empty">لا توجد تنبيهات</div>`}
				</div>
			</section>
		</div>
		${calendarCard(x.calendar)}`;
	}

	function calendarCard(c) {
		const start = d(c.start);
		const today = S.boot.today;
		const dows = ["أحد", "اثنين", "ثلاثاء", "أربعاء", "خميس", "جمعة", "سبت"];
		let cells = "";
		for (let i = 0; i < c.first_weekday; i++) cells += `<div class="d blank"></div>`;
		for (let n = 1; n <= c.days; n++) {
			const date = iso(new Date(start.getFullYear(), start.getMonth(), n));
			const dow = (c.first_weekday + n - 1) % 7;
			const leaves = c.leaves[n] || 0, exp = c.expiries[n] || 0;
			let cls = dow === 5 || dow === 6 ? "wk" : "";
			if (leaves) cls = "leave";
			if (exp) cls = "exp";
			if (date === today) cls = "today";
			const tip = [leaves ? `${leaves} في إجازة` : "", exp ? `${exp} انتهاء هوية/إقامة` : ""].filter(Boolean).join("، ");
			cells += `<div class="d ${cls}" ${tip ? `title="${esc(tip)}"` : ""}><span class="num">${n}</span>${leaves || exp ? `<small class="num">${leaves ? leaves : ""}${leaves && exp ? " · " : ""}${exp ? exp : ""}</small>` : ""}</div>`;
		}
		return `<section class="card">
			<div class="head" style="margin-bottom:14px"><h2>تقويم ${esc(AR_MONTH.format(start))}</h2>
				<div class="cal-legend"><span><i style="background:#E3E6FB"></i>إجازات معتمدة (العدد)</span><span><i style="background:#FBE3DE"></i>انتهاء هويات وإقامات</span><span><i style="background:var(--brand);border-radius:50%"></i>اليوم</span></div></div>
			<div class="cal">${dows.map((w) => `<div class="dow">${w}</div>`).join("")}${cells}</div>
		</section>`;
	}

	// ------------------------------------------------------------ requests
	async function viewRequests() {
		const cards = await api("requests", { company: S.company });
		const cols = [
			["new", "بانتظار الاعتماد", "var(--brand)", "var(--brand-tint)"],
			["payment", "سلف بانتظار الصرف", "var(--violet)", "var(--violet-tint)"],
			["done", "اكتمل خلال 14 يوماً", "var(--green)", "var(--green-tint)"],
		];
		S.counts.pending = cards.filter((c) => c.stage === "new").length;
		renderSide();
		const tagColor = (c) => (c.kind === "advance" ? "var(--violet)" : /مرض/.test(c.type) ? "var(--red)" : "var(--brand)");
		const html = `
		<div class="head"><div><h1>الطلبات</h1><p>الإجازات والسلف. «اعتماد» يعتمد الطلب نهائياً في النظام.</p></div>
			<div class="actions">${A("leaves") ? `<a class="btn primary" href="#/leaves/new">+ طلب إجازة</a>` : ""}${A("advances") ? `<a class="btn" href="#/advances/new">+ سلفة</a>` : ""}</div></div>
		<div class="card"><div class="board">
			${cols.map(([id, title, color, tint]) => {
				const list = cards.filter((c) => c.stage === id);
				return `<div class="col"><div class="col-h" style="border-color:${color}"><span>${title}</span><span class="n num">${fmt(list.length)}</span></div>
				${list.length ? list.map((c) => `<div class="req" style="background:${tint}">
					<span class="tag" style="background:${tagColor(c)}">${esc(c.type)}</span>
					<div class="who"><a href="#/employee/${encodeURIComponent(c.employee)}" style="color:inherit">${esc(c.who)}</a></div>
					<div class="det">${esc(c.detail)}${c.note ? `<br>${esc(c.note)}` : ""}</div>
					<div class="foot"><a href="#/employee/${encodeURIComponent(c.employee)}?tab=${c.kind === "advance" ? "advances" : "leaves"}"><span class="num">${esc(c.name)}</span></a>
						<div class="btns">${c.actions.includes("reject") ? `<button class="btn sm danger" data-act="reject" data-dt="${esc(c.doctype)}" data-name="${esc(c.name)}">رفض</button>` : ""}
						${c.actions.includes("approve") ? `<button class="btn sm primary" data-act="approve" data-dt="${esc(c.doctype)}" data-name="${esc(c.name)}">اعتماد</button>` : `<span>${esc(c.when)}</span>`}</div></div>
				</div>`).join("") : `<div class="empty">لا يوجد</div>`}</div>`;
			}).join("")}
		</div></div>`;
		return [html, () => {
			$$("[data-act]").forEach((b) => (b.onclick = async () => {
				if (b.dataset.dt === "Employee Advance" && b.dataset.act === "approve") {
					const c = cards.find((x) => x.name === b.dataset.name);
					advanceApproveDialog({ name: c.name, employee_name: c.who, advance_amount: c.amount, sahl_installments: c.installments, sahl_deduct_from: c.deduct_from }, show);
					return;
				}
				const verb = b.dataset.act === "approve" ? "اعتماد" : "رفض";
				if (!confirm(`${verb} الطلب ${b.dataset.name}؟ لا يمكن التراجع إلا بإلغاء المستند.`)) return;
				b.disabled = true;
				try {
					const r = await api("act_on_request", { doctype: b.dataset.dt, name: b.dataset.name, action: b.dataset.act }, true);
					toast([`تم ${verb} الطلب`, ...(r.postponed || [])].join(" — "), false, r.postponed && r.postponed.length ? 9000 : 4000);
					show();
				} catch (e) { toast(e.message, true); b.disabled = false; }
			}));
		}];
	}

	// ----------------------------------------------------------- employees
	async function viewEmployees(params) {
		const q = { search: params.get("q") || "", category: params.get("cat") || "", gosi_group: params.get("g") || "", start: +(params.get("start") || 0) };
		const page = 50;
		const x = await api("employees", { company: S.company, ...q, page_length: page });
		const link = (over) => {
			const p = new URLSearchParams({ q: q.search, cat: q.category, g: q.gosi_group, start: 0, ...over });
			[...p.keys()].forEach((k) => { if (!p.get(k) || p.get(k) === "0") p.delete(k); });
			return "#/employees" + (p.toString() ? "?" + p : "");
		};
		const html = `
		<div class="head"><div><h1>الموظفون</h1><p><span class="num">${fmt(x.total)}</span> موظف نشط</p></div>
			<div class="actions">${A("manager") ? `<a class="btn primary" href="#/employees/new">+ إضافة موظف</a>` : ""}</div></div>
		<div class="card">
			<div class="toolbar">
				<input type="search" id="q" placeholder="بحث بالاسم أو الرقم الوظيفي أو الهوية أو الجوال" value="${esc(q.search)}" aria-label="بحث">
				<div class="chips" role="group" aria-label="الفئة">
					${[["", "الكل"], ["staff", "موظفون إداريون"], ["worker", "عمال"]].map(([v, l]) => `<a class="chip" style="display:inline-flex;align-items:center;text-decoration:none;color:inherit" aria-pressed="${q.category === v}" href="${link({ cat: v })}">${l}</a>`).join("")}
				</div>
				<select id="g" aria-label="مجموعة التأمينات"><option value="">كل مجموعات التأمينات</option>
					${Object.entries(GROUP).map(([v, l]) => `<option value="${v}" ${q.gosi_group === v ? "selected" : ""}>${l}</option>`).join("")}</select>
			</div>
			<div class="table-wrap"><table class="t">
				<thead><tr><th>الموظف</th><th>المسمى</th><th>القسم</th><th>الفئة</th><th>التأمينات</th>${A("payroll") ? `<th class="n">الراتب الشهري</th>` : ""}<th>المباشرة</th></tr></thead>
				<tbody>${x.rows.map((r) => `<tr>
					<td><a href="#/employee/${encodeURIComponent(r.name)}"><b>${esc(r.employee_name)}</b></a><br><small class="num" style="color:var(--muted)">${esc(r.name)}</small></td>
					<td>${esc(r.designation || "—")}</td><td>${esc(r.department || "—")}</td>
					<td>${pill(CATEGORY[r.category] || r.category, r.category === "worker" ? "violet" : "blue")}</td>
					<td>${pill(GROUP[r.sahl_gosi_group] || "—", r.sahl_gosi_group === "Non-Saudi" ? "" : "green")}</td>
					${A("payroll") ? `<td class="n">${r.monthly == null ? pill("بدون راتب", "red") : money(r.monthly)}</td>` : ""}
					<td><span class="num">${esc(r.date_of_joining || "")}</span></td></tr>`).join("") || `<tr><td colspan="7" class="empty">لا نتائج</td></tr>`}</tbody>
			</table></div>
			<div class="pager"><span>عرض <span class="num">${fmt(x.rows.length ? q.start + 1 : 0)}–${fmt(q.start + x.rows.length)}</span> من <span class="num">${fmt(x.total)}</span></span>
				<div class="actions">${q.start > 0 ? `<a class="btn sm" href="${link({ start: Math.max(0, q.start - page) })}">السابق</a>` : ""}
				${q.start + page < x.total ? `<a class="btn sm" href="${link({ start: q.start + page })}">التالي</a>` : ""}</div></div>
		</div>`;
		return [html, () => {
			let timer;
			$("#q").oninput = (e) => { clearTimeout(timer); timer = setTimeout(() => (location.hash = link({ q: e.target.value })), 350); };
			$("#g").onchange = (e) => (location.hash = link({ g: e.target.value }));
			if (q.search) { const i = $("#q"); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }
		}];
	}

	// -------------------------------------------------------- new employee
	function rateOn(group, date) {
		let best = null;
		S.boot.gosi_rates.forEach((r) => { if (r.group === group && r.from_date <= date && (!best || r.from_date > best.from_date)) best = r; });
		return best || { employee: 0, employer: 0 };
	}

	async function viewNewEmployee() {
		const o = await api("employee_form_options", { company: S.company });
		const today = S.boot.today;
		const f = { employee_id: o.next_id || "", full_name: "", id_number: "", id_expiry: "", mobile: "", gender: "Male", date_of_birth: "", nationality: "",
			department: "", designation: "", reports_to: "", reports_to_label: "", grade: "", salary_group: "", date_of_joining: today,
			old_gosi: false, probation_days: o.probation_days, basic: "", housing: "", transport: "", other: "" };
		let saved = null, saving = false;

		const field = (key, label, attrs = "", hint = "") => `<label class="field" data-f="${key}">${label}
			<input name="${key}" value="${esc(f[key])}" ${attrs}>${hint ? `<span class="hint">${hint}</span>` : ""}<span class="msg"></span></label>`;
		const select = (key, label, options, placeholder = "اختر") => `<label class="field" data-f="${key}">${label}
			<select name="${key}"><option value="">${placeholder}</option>${options.map((x) => {
				const [v, l] = Array.isArray(x) ? x : [x, x];
				return `<option value="${esc(v)}" ${f[key] === v ? "selected" : ""}>${esc(l)}</option>`;
			}).join("")}</select><span class="msg"></span></label>`;

		const html = `
		<div class="head"><div><h1>إضافة موظف</h1><p>أدخل ما تعرفه فقط — النظام يُنشئ الباقي تلقائياً</p></div></div>
		${o.has_structure ? "" : `<div class="err-box">لا يوجد هيكل راتب موحّد للشركة المختارة، لذلك لا يمكن إضافة موظف لها من هنا.</div>`}
		<div class="form-layout">
			<form class="form-main" id="emp-form" novalidate>
				<fieldset><legend>١. البيانات الشخصية</legend><div class="fields">
					${field("full_name", "الاسم الكامل", 'placeholder="مثال: محمد عبدالله" required autocomplete="off"')}
					${field("id_number", "رقم الهوية / الإقامة", 'inputmode="numeric" maxlength="10" placeholder="10 أرقام" required', "يبدأ بـ 1 للسعودي و2 للمقيم")}
					<div class="field">الجنسية (تلقائي)<div class="ro" id="nat-ro">أدخل رقم الهوية</div></div>
					<span id="nat-wrap" hidden>${select("nationality", "الجنسية", o.nationalities.filter((n) => n !== "السعودية"))}</span>
					${field("id_expiry", "تاريخ انتهاء الهوية / الإقامة", 'type="date"')}
					${select("gender", "الجنس", [["Male", "ذكر"], ["Female", "أنثى"]], "اختر")}
					${field("date_of_birth", "تاريخ الميلاد", 'type="date" required')}
					${field("mobile", "الجوال", 'inputmode="tel" placeholder="05xxxxxxxx"')}
				</div></fieldset>
				<fieldset><legend>٢. العمل</legend><div class="fields">
					${field("employee_id", "الرقم الوظيفي", 'autocomplete="off" dir="ltr"', "مقترح: التالي بعد آخر موظف مُضاف")}
					${select("department", "القسم", o.departments.map((x) => [x, x.replace(/ - [^-]+$/, "")]))}
					${select("designation", "المسمى الوظيفي", o.designations)}
					${select("grade", "الفئة", o.grades.map((g) => [g.grade, `${g.grade} (${CATEGORY[g.category]})`]))}
					${o.salary_groups.length ? select("salary_group", "مجموعة الرواتب", o.salary_groups, "بدون مجموعة") : ""}
					<label class="field" data-f="reports_to">المدير المباشر
						<input name="reports_to_label" id="mgr" autocomplete="off" placeholder="ابحث بالاسم" value="">
						<div class="suggest" id="mgr-list" hidden></div><span class="msg"></span></label>
					${field("date_of_joining", "تاريخ المباشرة", 'type="date" required')}
					${field("probation_days", "فترة التجربة (يوم)", 'type="number" min="0" max="180"', "حتى 180 يوماً حسب تعديلات نظام العمل 2025")}
				</div>
				<label class="check" id="old-gosi-wrap" hidden><input type="checkbox" name="old_gosi"> مسجّل في التأمينات الاجتماعية قبل 3 يوليو 2024 (النظام القديم)</label>
				</fieldset>
				<fieldset><legend>٣. الراتب الشهري (ريال)</legend><div class="fields money">
					${["basic:الأساسي", "housing:السكن", "transport:النقل", "other:بدلات أخرى"].map((s) => { const [k, l] = s.split(":"); return `<label class="field money" data-f="${k}">${l}<input name="${k}" inputmode="decimal" value="" placeholder="0"><span class="msg"></span></label>`; }).join("")}
				</div>
				<button type="button" class="btn ghost" id="suggest" style="align-self:flex-start">اقتراح: السكن 25% والنقل 10% من الأساسي</button>
				</fieldset>
				<div class="form-foot">
					<button type="submit" class="btn primary" id="save" ${o.has_structure ? "" : "disabled"}>حفظ الموظف</button>
					<a class="btn" href="#/employees">إلغاء</a>
				</div>
			</form>
			<div class="form-side">
				<section class="preview" aria-live="polite" id="preview"></section>
				<section class="card" id="auto"></section>
			</div>
		</div>`;

		function calc() {
			const b = num(f.basic), h = num(f.housing), t = num(f.transport), x = num(f.other);
			const total = b + h + t + x;
			const first = String(f.id_number).trim().charAt(0);
			const saudi = first === "1", expat = first === "2";
			const group = saudi ? (f.old_gosi ? "Saudi - Old" : "Saudi - New") : "Non-Saudi";
			const r = rateOn(group, f.date_of_joining || S.boot.today);
			const base = Math.min(b + h, S.boot.gosi_max_base);
			const emp = (base * r.employee) / 100, comp = (base * r.employer) / 100;
			return { total, saudi, expat, group, r, base, emp, comp };
		}

		function paint() {
			const c = calc();
			$("#nat-ro").textContent = c.saudi ? "سعودي" : c.expat ? "غير سعودي (إقامة)" : "أدخل رقم الهوية";
			$("#nat-wrap").hidden = !c.expat;
			$("#old-gosi-wrap").hidden = !c.saudi;
			$("#preview").innerHTML = `<h2>معاينة الراتب — تتحدّث مباشرة</h2><div class="rows">
				<div class="row"><span>الإجمالي</span><b class="num">${fmt(c.total)}</b></div>
				<div class="row"><span>خصم التأمينات (<span class="num">${fmt(c.r.employee)}%</span>)</span><b class="num">− ${fmt(c.emp)}</b></div>
				<div class="sep"></div>
				<div class="row big"><span>صافي الراتب</span><b class="num">${fmt(c.total - c.emp)}</b></div>
				<div class="row small"><span>حصة الشركة في التأمينات (<span class="num">${fmt(c.r.employer)}%</span>)</span><b class="num">${fmt(c.comp)}</b></div>
				<div class="row small"><span>تكلفة الموظف على الشركة</span><b class="num">${fmt(c.total + c.comp)}</b></div></div>
				<p>وعاء التأمينات = الأساسي + السكن (<span class="num">${fmt(c.base)}</span>)، بحد أقصى <span class="num">${fmt(S.boot.gosi_max_base)}</span>. المجموعة: ${esc(GROUP[c.group])}. النسب من جدول نسب التأمينات.</p>`;
			const join = f.date_of_joining || S.boot.today;
			const probEnd = addDays(join, Math.max(0, num(f.probation_days)) - 1);
			const contractEnd = (() => { const x = d(join); x.setFullYear(x.getFullYear() + 1); x.setDate(x.getDate() - 1); return iso(x); })();
			const grade = o.grades.find((g) => g.grade === f.grade);
			const items = [
				["ملف الموظف", saved ? `${saved.employee_name} — ${saved.employee}` : (f.employee_id ? `بالرقم الوظيفي ${f.employee_id}` : "برقم وظيفي تلقائي")],
				["تعيين الراتب على الهيكل الموحّد", "من المبالغ المُدخلة، ساري من تاريخ المباشرة — بدون شاشة هياكل"],
				["مجموعة التأمينات", c.saudi || c.expat ? `${GROUP[c.group]} — موظف ${fmt(c.r.employee)}% / شركة ${fmt(c.r.employer)}%` : "تُحدَّد بعد إدخال رقم الهوية"],
				["الفئة", grade ? CATEGORY[grade.category] + " — تحدد حسابات القيد" : "اختر الفئة (موظف إداري أو عامل)"],
				["نهاية فترة التجربة", num(f.probation_days) ? probEnd : "بدون فترة تجربة"],
				["العقد", c.expat ? `سنة واحدة تنتهي ${contractEnd}` : "غير محدد المدة"],
				["التنبيهات", c.expat ? "انتهاء الإقامة + نهاية التجربة + نهاية العقد" : "نهاية التجربة"],
			];
			$("#auto").innerHTML = `<h2 style="margin:0 0 12px;font-size:15px">${saved ? "تم إنشاؤه تلقائياً" : "سيُنشئه النظام تلقائياً عند الحفظ"}</h2>
				<div class="auto ${saved ? "done" : ""}">${items.map(([t, s]) => `<div class="it"><span class="ic" aria-hidden="true"><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5L20 7"/></svg></span>
				<div><div class="t">${esc(t)}</div><div class="s">${esc(s)}</div></div></div>`).join("")}</div>
				${saved ? `<div class="ok-box" role="status">تم حفظ ${esc(saved.employee_name)} وتعيين راتبه في خطوة واحدة.<br>
					<a href="#/employee/${encodeURIComponent(saved.employee)}">فتح ملف الموظف</a> · <a href="#/employees/new" id="another">إضافة موظف آخر</a></div>` : ""}`;
			const another = $("#another");
			if (another) another.onclick = (e) => { e.preventDefault(); show(); };
		}

		function validate() {
			const errs = {};
			if (!f.full_name.trim() || f.full_name.trim().split(/\s+/).length < 2) errs.full_name = "أدخل الاسم الأول واسم العائلة على الأقل";
			if (!/^[12]\d{9}$/.test(f.id_number.trim())) errs.id_number = "10 أرقام تبدأ بـ 1 أو 2";
			if (calc().expat && !f.nationality) errs.nationality = "اختر الجنسية";
			if (!f.gender) errs.gender = "مطلوب";
			if (!f.date_of_birth) errs.date_of_birth = "مطلوب";
			if (!f.date_of_joining) errs.date_of_joining = "مطلوب";
			if (!f.grade) errs.grade = "اختر الفئة";
			if (num(f.basic) <= 0) errs.basic = "أدخل الراتب الأساسي";
			if (num(f.probation_days) > 180) errs.probation_days = "الحد الأقصى 180 يوماً";
			$$(".field[data-f]").forEach((el) => {
				const e = errs[el.dataset.f];
				el.classList.toggle("err", !!e);
				const m = $(".msg", el);
				if (m) m.textContent = e || "";
			});
			return errs;
		}

		return [html, () => {
			const form = $("#emp-form");
			form.addEventListener("input", (e) => {
				const t = e.target;
				if (!t.name || t.id === "mgr") return;
				f[t.name] = t.type === "checkbox" ? t.checked : t.value;
				saved = null;
				paint();
			});
			form.addEventListener("change", (e) => { if (e.target.name && e.target.type !== "checkbox" && e.target.id !== "mgr") { f[e.target.name] = e.target.value; paint(); } });
			$("#suggest").onclick = () => {
				const b = num(f.basic);
				f.housing = String(Math.round(b * 0.25)); f.transport = String(Math.round(b * 0.1));
				form.housing.value = f.housing; form.transport.value = f.transport; paint();
			};
			// manager search
			const mgr = $("#mgr"), list = $("#mgr-list");
			let timer;
			mgr.oninput = () => {
				f.reports_to = "";
				clearTimeout(timer);
				const txt = mgr.value.trim();
				if (txt.length < 2) { list.hidden = true; return; }
				timer = setTimeout(async () => {
					const rows = await api("search_employees", { txt, company: S.company });
					list.innerHTML = rows.map((r) => `<button type="button" data-v="${esc(r.name)}" data-l="${esc(r.employee_name)}">${esc(r.employee_name)} <small class="num" style="color:var(--muted)">${esc(r.name)}${r.designation ? " · " + esc(r.designation) : ""}</small></button>`).join("") || `<div class="empty">لا نتائج</div>`;
					list.hidden = false;
				}, 250);
			};
			list.onclick = (e) => {
				const b = e.target.closest("button");
				if (!b) return;
				f.reports_to = b.dataset.v; mgr.value = b.dataset.l; list.hidden = true;
			};
			mgr.onblur = () => setTimeout(() => (list.hidden = true), 200);

			form.onsubmit = async (e) => {
				e.preventDefault();
				if (saving) return;
				const errs = validate();
				if (Object.keys(errs).length) { toast("راجع الحقول المظللة"); const first = $(".field.err input, .field.err select"); if (first) first.focus(); return; }
				saving = true;
				$("#save").disabled = true;
				try {
					saved = await api("create_employee", { data: JSON.stringify({ ...f, company: S.company }) }, true);
					toast(`تم حفظ ${saved.employee_name} (${saved.employee})`);
					paint();
					$("#preview").scrollIntoView({ behavior: "smooth", block: "start" });
				} catch (err) { toast(err.message, true); }
				saving = false;
				$("#save").disabled = false;
			};
			paint();
		}];
	}

	// ----------------------------------------------------------- attendance
	async function viewAttendance(params) {
		const date = params.get("date") || S.boot.today;
		const status = params.get("status") || "";
		const x = await api("attendance", { company: S.company, date, status });
		const link = (over) => { const p = new URLSearchParams({ date, status, ...over }); if (!p.get("status")) p.delete("status"); return "#/attendance?" + p; };
		const total = Object.values(x.counts).reduce((a, b) => a + b, 0);
		const html = `
		<div class="head"><div><h1>الحضور</h1><p>${esc(AR_DATE.format(d(date)))}</p></div>
			<div class="actions month-nav"><a class="btn sm" href="#/reports/attendance?month=${esc(String(date).slice(0, 7))}">التقرير الشهري</a>
				<a class="btn sm" href="${link({ date: addDays(date, -1) })}" aria-label="اليوم السابق">السابق</a>
				<input type="date" id="date" value="${esc(date)}" class="btn sm" aria-label="التاريخ">
				<a class="btn sm" href="${link({ date: addDays(date, 1) })}" aria-label="اليوم التالي">التالي</a>
			</div></div>
		<div class="card">
			<div class="toolbar"><div class="chips" role="group" aria-label="الحالة">
				<a class="chip" style="display:inline-flex;align-items:center;text-decoration:none;color:inherit" aria-pressed="${!status}" href="${link({ status: "" })}">الكل <span class="num">&nbsp;${fmt(total)}</span></a>
				${Object.entries(STATUS).filter(([k]) => x.counts[k]).map(([k, [l]]) => `<a class="chip" style="display:inline-flex;align-items:center;text-decoration:none;color:inherit" aria-pressed="${status === k}" href="${link({ status: k })}">${l} <span class="num">&nbsp;${fmt(x.counts[k])}</span></a>`).join("")}
			</div></div>
			<div class="table-wrap"><table class="t">
				<thead><tr><th>الموظف</th><th>القسم</th><th>الحالة</th><th>نوع الإجازة</th><th>دخول</th><th>خروج</th></tr></thead>
				<tbody>${x.rows.slice(0, 400).map((r) => { const [l, c] = STATUS[r.status] || [r.status, ""]; return `<tr>
					<td><a href="#/employee/${encodeURIComponent(r.employee)}"><b>${esc(r.employee_name)}</b></a> <small class="num" style="color:var(--muted)">${esc(r.employee)}</small></td><td>${esc(r.department || "—")}</td>
					<td>${pill(l, c)} ${r.late ? pill("متأخر/خروج مبكر", "red") : ""}</td><td>${esc(r.leave_type || "")}</td>
					<td><span class="num">${esc(r.in_time || "")}</span></td><td><span class="num">${esc(r.out_time || "")}</span></td></tr>`; }).join("") || `<tr><td colspan="6" class="empty">لا سجلات</td></tr>`}</tbody>
			</table></div>
			${x.rows.length > 400 ? `<div class="pager">يُعرض أول 400 من ${fmt(x.rows.length)} — اختر حالة لتضييق القائمة</div>` : ""}
		</div>`;
		return [html, () => { $("#date").onchange = (e) => (location.hash = link({ date: e.target.value })); }];
	}

	// -------------------------------------------------------------- payroll
	async function viewPayroll(params) {
		const x = await api("payroll_month", { company: S.company, month: params.get("month") || S.boot.today });
		const link = (m) => "#/payroll?month=" + m;
		const html = `
		<div class="head"><div><h1>الرواتب</h1><p>${esc(AR_MONTH.format(d(x.month)))} — <span class="num">${fmt(x.count)}</span> قسيمة من <span class="num">${fmt(x.active)}</span> موظف</p></div>
			<div class="actions"><div class="month-nav"><a class="btn sm" href="${link(x.prev)}">الشهر السابق</a><a class="btn sm" href="${link(x.next)}">الشهر التالي</a></div>
			</div></div>
		<div class="card" id="run"><div class="empty">جارٍ تحميل مجموعات الرواتب…</div></div>
		<div class="card"><div class="sum">
			<div><b class="num">${fmt(x.gross)}</b><span>إجمالي المستحقات</span></div>
			<div><b class="num">${fmt(x.gosi)}</b><span>التأمينات (حصة الموظفين)</span></div>
			<div><b class="num">${fmt(x.deductions)}</b><span>إجمالي الاستقطاعات</span></div>
			<div><b class="num">${fmt(x.net)}</b><span>صافي الرواتب</span></div>
			<div><b class="num">${fmt(x.submitted)} / ${fmt(x.draft)}</b><span>معتمدة / مسودة</span></div>
		</div></div>
		<div class="card"><div class="toolbar"><input type="search" id="pq" placeholder="بحث باسم الموظف" aria-label="بحث"></div>
			<div class="table-wrap"><table class="t" id="pt">
				<thead><tr><th>الموظف</th><th class="n">أيام الراتب</th><th class="n">غياب</th><th class="n">بدون راتب</th><th class="n">أيام التأمينات</th><th class="n">المستحقات</th><th class="n">التأمينات</th><th class="n">الصافي</th><th>الحالة</th></tr></thead>
				<tbody>${x.rows.map((r) => `<tr data-s="${esc((r.employee_name + " " + r.employee).toLowerCase())}">
					<td><a href="#/slip/${encodeURIComponent(r.name)}"><b>${esc(r.employee_name)}</b></a> <small class="num" style="color:var(--muted)">${esc(r.employee)}</small></td>
					<td class="n">${money(r.days)}</td><td class="n">${money(r.absent_days)}</td><td class="n">${money(r.leave_without_pay)}</td>
					<td class="n">${r.sahl_gosi_days ? money(r.sahl_gosi_days) : "—"}</td>
					<td class="n">${money(r.gross_pay)}</td><td class="n">${money(r.gosi)}</td><td class="n"><b>${money(r.net_pay)}</b></td>
					<td>${r.docstatus === 1 ? pill("معتمدة", "green") : pill("مسودة", "")}</td></tr>`).join("") || `<tr><td colspan="9" class="empty">لا توجد قسائم لهذا الشهر بعد</td></tr>`}</tbody>
			</table></div></div>`;
		return [html, () => {
			loadRun(x.month);
			$("#pq").oninput = (e) => { const v = e.target.value.trim().toLowerCase(); $$("#pt tbody tr").forEach((tr) => (tr.hidden = v && !(tr.dataset.s || "").includes(v))); };
		}];
	}

	// ----------------------------------------------------------------- GOSI
	async function viewGosi() {
		const x = await api("gosi_overview", { company: S.company });
		const totals = x.groups.reduce((a, g) => ({ count: a.count + g.count, base: a.base + g.base, employee: a.employee + g.employee, employer: a.employer + g.employer }), { count: 0, base: 0, employee: 0, employer: 0 });
		const html = `
		<div class="head"><div><h1>التأمينات الاجتماعية</h1><p>التقدير الشهري من رواتب الموظفين الحالية. الغياب والإجازات لا تُنقص الاشتراك.</p></div></div>
		<div class="card"><h2>الاشتراك الشهري حسب المجموعة</h2><p class="sub">الوعاء = الأساسي + السكن، بحد أقصى ${fmt(x.max_base)} ريال</p>
			<div class="table-wrap"><table class="t">
				<thead><tr><th>المجموعة</th><th class="n">الموظفون</th><th class="n">الوعاء</th><th class="n">نسبة الموظف</th><th class="n">حصة الموظفين</th><th class="n">نسبة الشركة</th><th class="n">حصة الشركة</th></tr></thead>
				<tbody>${x.groups.map((g) => `<tr><td><b>${esc(GROUP[g.group])}</b></td><td class="n">${money(g.count)}</td><td class="n">${money(g.base)}</td>
					<td class="n"><span class="num">${fmt(g.employee_rate)}%</span></td><td class="n">${money(g.employee)}</td>
					<td class="n"><span class="num">${fmt(g.employer_rate)}%</span></td><td class="n">${money(g.employer)}</td></tr>`).join("")}
					<tr><td><b>الإجمالي</b></td><td class="n"><b>${money(totals.count)}</b></td><td class="n"><b>${money(totals.base)}</b></td><td></td><td class="n"><b>${money(totals.employee)}</b></td><td></td><td class="n"><b>${money(totals.employer)}</b></td></tr></tbody>
			</table></div></div>
		<div class="card"><div class="head"><div><h2>جدول النسب</h2><p class="sub" style="margin:2px 0 0">كل نسبة تسري من تاريخها. لتغيير نسبة أضف سطراً جديداً بتاريخ السريان، ولا تعدّل السطر القديم حتى تبقى الرواتب السابقة صحيحة.</p></div></div>
			<div class="table-wrap" style="margin-top:12px"><table class="t">
				<thead><tr><th>المجموعة</th><th>يسري من</th><th class="n">نسبة الموظف</th><th class="n">نسبة الشركة</th><th>ملاحظة</th>${x.can_edit ? "<th></th>" : ""}</tr></thead>
				<tbody>${x.rates.map((r) => `<tr><td>${esc(GROUP[r.gosi_group])}</td><td><span class="num">${esc(r.from_date)}</span></td>
					<td class="n"><span class="num">${fmt(r.employee_rate)}%</span></td><td class="n"><span class="num">${fmt(r.employer_rate)}%</span></td><td>${esc(r.note || "")}</td>
					${x.can_edit ? `<td><button class="btn sm danger" data-del="${esc(r.name)}">حذف</button></td>` : ""}</tr>`).join("")}</tbody>
			</table></div>
			${x.can_edit ? `<form id="rate-form" class="fields" style="margin-top:16px;align-items:end">
				<label class="field">المجموعة<select name="gosi_group" required>${Object.entries(GROUP).map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select></label>
				<label class="field">يسري من<input type="date" name="from_date" required></label>
				<label class="field money">نسبة الموظف %<input name="employee_rate" inputmode="decimal" required placeholder="10.75"></label>
				<label class="field money">نسبة الشركة %<input name="employer_rate" inputmode="decimal" required placeholder="12.75"></label>
				<label class="field">ملاحظة<input name="note" placeholder="مثال: حسب فاتورة التأمينات"></label>
				<button class="btn primary" type="submit">إضافة النسبة</button></form>` : ""}
		</div>`;
		return [html, () => {
			const form = $("#rate-form");
			if (form) form.onsubmit = async (e) => {
				e.preventDefault();
				const data = Object.fromEntries(new FormData(form));
				if (!data.from_date || data.employee_rate === "" || data.employer_rate === "") { toast("أكمل الحقول"); return; }
				if (!confirm(`إضافة نسبة ${data.employee_rate}% للموظف و${data.employer_rate}% للشركة لمجموعة «${GROUP[data.gosi_group]}» من ${data.from_date}؟ ستُطبق على كل قسيمة تنتهي بعد هذا التاريخ.`)) return;
				try { await api("save_gosi_rate", { data: JSON.stringify(data) }, true); await refreshBoot(); toast("تمت إضافة النسبة"); show(); }
				catch (err) { toast(err.message, true); }
			};
			$$("[data-del]").forEach((b) => (b.onclick = async () => {
				if (!confirm("حذف هذه النسبة؟ القسائم الجديدة ستُحسب بالنسبة السابقة لها.")) return;
				try { await api("delete_gosi_rate", { name: b.dataset.del }, true); await refreshBoot(); toast("تم الحذف"); show(); }
				catch (err) { toast(err.message, true); }
			}));
		}];
	}

	// --------------------------------------------------------------- alerts
	async function viewAlerts(params) {
		const items = await api("alerts", { company: S.company });
		const kinds = [
			["id_expired", "هويات وإقامات منتهية حسب النظام", "high"], ["id", "هويات وإقامات تنتهي خلال 30 يوماً", "high"],
			["leave_year", "أرصدة الإجازات للسنة الجديدة", "high"], ["salary", "موظفون بدون راتب مُعيَّن", "high"], ["qiwa", "عقود منتهية في قوى لموظفين على رأس العمل", "high"], ["leave_pay", "إجازات سنوية قريبة لم يُصرف بدلها", "medium"], ["sick", "مراحل الإجازة المرضية", "medium"],
			["probation", "فترات تجربة تنتهي", "medium"], ["contract", "عقود تنتهي خلال 60 يوماً", "low"],
		];
		const open = params.get("kind");
		S.counts.alerts = items.length;
		renderSide();
		return `
		<div class="head"><div><h1>التنبيهات</h1><p><span class="num">${fmt(items.length)}</span> تنبيه. اضغط على الموظف لفتح ملفه وتحديثه.</p></div></div>
		${kinds.map(([k, title, level]) => {
			const list = items.filter((a) => a.kind === k);
			if (!list.length) return "";
			return `<details class="card" ${open === k || (!open && list.length <= 10) ? "open" : ""}>
				<summary style="cursor:pointer;display:flex;align-items:center;gap:10px"><span class="alert ${level}" style="padding:0;background:none"><span class="dot" style="margin:0"></span></span>
					<h2 style="flex:1">${title}</h2><span class="pill num">${fmt(list.length)}</span></summary>
				<div class="table-wrap" style="margin-top:12px"><table class="t"><tbody>
					${list.map((a) => `<tr><td>${a.link ? `<a href="#/${a.link.split("?")[0].split("/").map(encodeURIComponent).join("/")}${a.link.includes("?") ? "?" + a.link.split("?")[1] : ""}">${esc(a.title)}</a>` : a.employee ? `<a href="#/employee/${encodeURIComponent(a.employee)}?tab=data">${esc(a.title)}</a>` : esc(a.title)}</td><td style="color:var(--soft)">${esc(a.detail)}</td></tr>`).join("")}
				</tbody></table></div></details>`;
		}).join("") || `<div class="card empty">لا توجد تنبيهات</div>`}`;
	}

	// ------------------------------------------------------ shared widgets
	function bindEmpSearch(input, list, onPick, method = "search_employees") {
		let timer;
		input.addEventListener("input", () => {
			onPick(null);
			clearTimeout(timer);
			const txt = input.value.trim();
			if (txt.length < 2) { list.hidden = true; return; }
			timer = setTimeout(async () => {
				const rows = await api(method, { txt, company: S.company });
				list.innerHTML = rows.map((r) => `<button type="button" data-v="${esc(r.name)}" data-l="${esc(r.employee_name)}">${esc(r.employee_name)} <small class="num" style="color:var(--muted)">${esc(r.name)}${r.designation ? " · " + esc(r.designation) : ""}</small>${r.status && r.status !== "Active" ? " " + pill(r.status === "Left" ? "ترك العمل" : r.status, "red") : ""}</button>`).join("") || `<div class="empty">لا نتائج</div>`;
				list.hidden = false;
			}, 250);
		});
		list.addEventListener("click", (e) => {
			const b = e.target.closest("button");
			if (!b) return;
			input.value = b.dataset.l;
			list.hidden = true;
			onPick({ name: b.dataset.v, employee_name: b.dataset.l });
		});
		input.addEventListener("blur", () => setTimeout(() => (list.hidden = true), 200));
	}

	function modal(title, body, submitLabel, onSubmit) {
		const dlg = document.createElement("dialog");
		dlg.className = "dlg";
		dlg.innerHTML = `<form method="dialog" class="dlg-form"><h2>${esc(title)}</h2>${body}
			<div class="form-foot"><button class="btn primary" value="ok">${esc(submitLabel)}</button><button class="btn" value="cancel" formnovalidate>إلغاء</button></div></form>`;
		document.body.appendChild(dlg);
		const form = $("form", dlg);
		form.addEventListener("submit", async (e) => {
			if (e.submitter && e.submitter.value === "cancel") return;
			e.preventDefault();
			const btn = $(".btn.primary", dlg);
			btn.disabled = true;
			try { await onSubmit(Object.fromEntries(new FormData(form)), dlg); dlg.close(); }
			catch (err) { toast(err.message, true); }
			btn.disabled = false;
		});
		dlg.addEventListener("close", () => dlg.remove());
		dlg.showModal();
		return dlg;
	}

	const nextMonth = () => { const x = d(S.boot.today); return iso(new Date(x.getFullYear(), x.getMonth() + 1, 1)); };
	const monthInput = (name, value) => `<input type="month" name="${name}" value="${esc(String(value || nextMonth()).slice(0, 7))}">`;
	const LEAVE_STATUS = { Open: ["بانتظار الاعتماد", "blue"], Approved: ["معتمدة", "green"], Rejected: ["مرفوضة", "red"], Cancelled: ["ملغاة", ""] };
	const ADV_STATUS = { Draft: ["بانتظار الاعتماد", "blue"], Unpaid: ["معتمدة — بانتظار الصرف", "violet"], Paid: ["مصروفة", "green"], Claimed: ["مسوّاة", "green"], Returned: ["مستردة", "green"], "Partly Claimed and Returned": ["مسوّاة جزئياً", "green"], Cancelled: ["ملغاة", ""] };

	function advanceApproveDialog(adv, after) {
		const amount = num(adv.advance_amount);
		modal(`اعتماد سلفة ${adv.employee_name || ""}`, `
			<p class="sub">المبلغ <b class="num">${fmt(amount)}</b> ريال. حدّد طريقة الخصم من الراتب، أو اترك الأقساط 0 لتحديدها لاحقاً.</p>
			<div class="fields">
				<label class="field">عدد الأقساط الشهرية<input name="installments" type="number" min="0" max="60" value="${esc(adv.sahl_installments || 1)}" required></label>
				<label class="field">يبدأ الخصم من شهر${monthInput("deduct_from", adv.sahl_deduct_from)}</label>
			</div><p class="hint" id="inst-hint"></p>`,
			"اعتماد السلفة",
			async (v) => {
				const r = await api("approve_advance", { name: adv.name, installments: v.installments, deduct_from: v.deduct_from ? v.deduct_from + "-01" : "" }, true);
				toast(r.plan ? `تم الاعتماد: ${fmt(r.plan.monthly)} ريال شهرياً من ${r.plan.from} إلى ${r.plan.to}` : "تم اعتماد السلفة");
				after && after();
			});
		const inst = $("dialog [name=installments]"), hint = $("#inst-hint");
		const upd = () => { const n = num(inst.value); hint.textContent = n > 0 ? `القسط الشهري ${fmt(amount / n)} ريال` : "بدون خصم تلقائي"; };
		inst.oninput = upd; upd();
	}

	async function leavePayDialog(leave) {
		let c;
		try { c = await api("leave_pay_context", { leave }); } catch (err) { toast(err.message, true); return; }
		if (c.paid) { toast("صُرف بدل هذه الإجازة مسبقاً"); return; }
		if (!c.account) { toast("لا يوجد حساب «بدل إجازة مستحقة» لهذه الشركة", true); return; }
		const slipOk = c.worked_days > 0 && !c.slip;
		const dlg = modal(`صرف بدل إجازة ${c.employee_name}`, `
			<p class="sub">${esc(c.leave_type)}: <b class="num">${fmt(c.days)}</b> يوم من <span class="num">${esc(c.from_date)}</span> إلى <span class="num">${esc(c.to_date)}</span></p>
			<div class="kv" style="margin-bottom:14px"><span>الراتب الشهري</span>${money(c.monthly)}<span>الأجر اليومي (÷ 30)</span>${money(c.daily)}<span>المحسوب (${fmt(c.days)} يوم)</span><b>${money(c.amount)}</b></div>
			<div class="fields">
				<label class="field money">المبلغ المصروف<input name="amount" inputmode="decimal" value="${esc(c.amount)}" required></label>
				<label class="field">يُصرف من<select name="bank">${c.banks.map((b) => `<option value="${esc(b)}" ${b === c.default_bank ? "selected" : ""}>${esc(b.replace(/ - [^-]+$/, ""))}</option>`).join("")}</select></label>
			</div>
			<p class="hint">يُنشأ قيد: من حـ/ ${esc(c.account.replace(/ - [^-]+$/, ""))} (الموظف) إلى حـ/ البنك.</p>
			${c.can_post ? `<label class="check"><input type="checkbox" name="post"> ترحيل القيد الآن (بدون تحديد يُحفظ مسودة لتُرحّله الحسابات)</label>` : `<p class="hint">يُحفظ القيد مسودة لتُرحّله الحسابات.</p>`}
			${slipOk ? `<label class="check"><input type="checkbox" name="early_slip" ${c.slip_ready ? "checked" : "disabled"}> إنشاء قسيمة ${esc(AR_MONTH.format(d(c.month)))} الآن لأيام العمل قبل الإجازة (<span class="num">${fmt(c.worked_days)}</span> يوم)</label>
				${c.slip_ready ? "" : `<p class="hint">متاح من <span class="num">${esc(c.slip_from)}</span> (آخر يوم عمل)، لأن الأيام غير المسجّل حضورها تُحسب غياباً.</p>`}` : c.slip ? `<p class="hint">قسيمة ${esc(AR_MONTH.format(d(c.month)))} موجودة: <a href="#/slip/${encodeURIComponent(c.slip.name)}">${esc(c.slip.name)}</a></p>` : ""}
			${c.installments.length ? `<div class="err-box" style="margin-top:10px">أقساط سلف تقع في أشهر الإجازة: ${c.installments.map((i) => `<span class="num">${fmt(i.amount)}</span> (${esc(i.from.slice(0, 7))} → ${esc(i.to.slice(0, 7))})`).join("، ")}. قد يصبح صافي قسيمة تلك الأشهر سالباً.</div>` : ""}`,
			"صرف البدل",
			async (v) => {
				if (num(v.amount) <= 0) throw new Error("أدخل المبلغ");
				const r = await api("pay_leave", { leave, amount: num(v.amount), bank_account: v.bank, post: v.post ? 1 : 0, early_slip: v.early_slip ? 1 : 0 }, true);
				toast(`${r.posted ? "تم ترحيل" : "تم إنشاء"} قيد بدل الإجازة ${fmt(r.amount)} ريال${r.slip ? " وقسيمة أيام العمل" : ""}`);
				show();
			});
		return dlg;
	}

	const stripTags = textOf;

	async function balanceFixDialog(e) {
		let c;
		try { c = await api("leave_balance_context", { employee: e.name }); } catch (err) { toast(err.message, true); return; }
		const types = [...c.types].sort((a, b) => (b.allocated - a.allocated));
		const dlg = modal(`تصحيح رصيد إجازات ${e.employee_name}`, `
			<p class="sub">أدخل الرصيد الصحيح كما هو بتاريخ <span class="num">${esc(c.today)}</span>. يُضاف الفرق إلى التخصيص الحالي أو يُخصم منه، ويُسجَّل مع السبب في ملف الموظف.</p>
			<div class="fields">
				<label class="field">نوع الإجازة<select name="leave_type" required>${types.map((t) => `<option value="${esc(t.name)}">${esc(t.name)}${t.allocated ? ` — الحالي ${fmt(t.balance)}` : " — بلا رصيد"}</option>`).join("")}</select></label>
				<label class="field">الرصيد الصحيح (يوم)<input name="new_balance" inputmode="decimal" required></label>
			</div>
			<div class="kv" style="margin:12px 0"><span>الرصيد الحالي</span><b class="num" id="fx-old">—</b><span>الفرق</span><b class="num" id="fx-delta">—</b></div>
			<label class="field">سبب التصحيح<textarea name="reason" rows="2" required placeholder="مثال: رصيد قديم غير مسجّل من النظام السابق"></textarea></label>`,
			"حفظ التصحيح",
			async (v) => {
				if (v.new_balance === "" || isNaN(num(v.new_balance))) throw new Error("أدخل الرصيد الصحيح");
				const r = await api("adjust_leave_balance", { employee: e.name, leave_type: v.leave_type, new_balance: num(v.new_balance), reason: v.reason }, true);
				toast(`تم تصحيح رصيد «${v.leave_type}» من ${fmt(r.old)} إلى ${fmt(r.new)} يوم`);
				show();
			});
		const form = $("form", dlg);
		const paint = () => {
			const t = types.find((x) => x.name === form.leave_type.value) || {};
			const old = t.allocated ? t.balance : 0;
			$("#fx-old", dlg).textContent = fmt(old);
			const nb = form.new_balance.value === "" ? null : num(form.new_balance.value);
			const delta = nb == null || isNaN(nb) ? null : Math.round((nb - old) * 100) / 100;
			const el = $("#fx-delta", dlg);
			el.textContent = delta == null ? "—" : `${delta > 0 ? "+" : ""}${fmt(delta)}`;
			el.style.color = delta > 0 ? "var(--green)" : delta < 0 ? "var(--red)" : "inherit";
		};
		form.addEventListener("input", paint);
		paint();
		return dlg;
	}

	// ---------------------------------------------------------- profile
	const TAB_NEED = { salary: "payroll", slips: "payroll", leaves: "leaves", advances: "advances" };
	const TABS =[["", "نظرة عامة"], ["data", "البيانات"], ["salary", "الراتب"], ["leaves", "الإجازات"], ["advances", "السلف"], ["slips", "قسائم الرواتب"], ["files", "المرفقات"]];

	async function viewProfile(id, params) {
		const p = await api("employee_profile", { name: id });
		const e = p.employee;
		let tab = params.get("tab") || "";
		if (TAB_NEED[tab] && !A(TAB_NEED[tab])) tab = "";
		const s = p.salary;
		const head = `
		<div class="head">
			<div style="display:flex;gap:14px;align-items:center">
				<div class="avatar" aria-hidden="true">${esc((e.employee_name || "?").slice(0, 1))}</div>
				<div><h1 style="font-size:22px">${esc(e.employee_name)}</h1>
				<p><span class="num">${esc(e.name)}</span> · ${esc(e.designation || "بدون مسمى")} · ${esc((e.department || "").replace(/ - [^-]+$/, ""))}
				${e.status !== "Active" ? pill(e.status === "Left" ? "ترك العمل" : e.status, "red") : ""}</p></div>
			</div>
			<div class="actions">
				${A("leaves") ? `<a class="btn" href="#/leaves/new?employee=${encodeURIComponent(e.name)}">طلب إجازة</a>` : ""}
				${A("advances") ? `<a class="btn" href="#/advances/new?employee=${encodeURIComponent(e.name)}">سلفة</a>` : ""}
				<a class="btn" href="#/reports/employee?employee=${encodeURIComponent(e.name)}">كشف الموظف</a>
				${A("letters") ? `<a class="btn" href="#/letters/new?employee=${encodeURIComponent(e.name)}">خطاب</a>` : ""}
				${A("payroll") ? `<a class="btn" href="#/reports/financial?employee=${encodeURIComponent(e.name)}">كشف حساب</a>
				<a class="btn" href="#/eos/calc?employee=${encodeURIComponent(e.name)}">نهاية الخدمة</a>` : ""}
				${p.can_edit ? `<a class="btn primary" href="#/employee/${encodeURIComponent(e.name)}?tab=data">تعديل البيانات</a>` : ""}
			</div>
		</div>
		<nav class="tabs" aria-label="أقسام ملف الموظف">${TABS.filter(([k]) => !TAB_NEED[k] || A(TAB_NEED[k])).map(([k, l]) => `<a href="#/employee/${encodeURIComponent(e.name)}${k ? "?tab=" + k : ""}" ${tab === k ? 'aria-current="page"' : ""}>${l}${k === "files" && p.files.length ? ` <span class="count">${fmt(p.files.length)}</span>` : ""}</a>`).join("")}</nav>`;

		let body = "", after = null;
		if (tab === "") {
			const a = p.attendance_month;
			body = `
			<div class="grid three">
				${A("payroll") ? `<section class="card"><h2>الراتب الشهري</h2><p class="sub">${s ? `ساري من <span class="num">${esc(s.from_date)}</span>` : "لا يوجد راتب مُعيَّن"}</p>
					${s ? `<div class="kv"><span>الأساسي</span>${money(s.base)}<span>السكن</span>${money(s.custom_housing)}<span>النقل</span>${money(s.custom_transportation)}<span>بدلات أخرى</span>${money(s.variable)}<span><b>الإجمالي</b></span><b>${money(s.total)}</b></div>` : ""}</section>` : ""}
				<section class="card"><h2>التصنيف</h2><p class="sub">يحدد مكونات الراتب والتأمينات</p>
					<div class="kv"><span>الفئة</span><span>${esc(CATEGORY[p.category])}</span><span>التأمينات</span><span>${esc(GROUP[p.gosi_group] || "—")}</span>
					<span>الهوية</span><span class="num">${esc(e.custom_id_number || "—")}</span><span>انتهاء الهوية</span><span class="num">${esc(e.custom_id_expiration_date || "—")}</span>
					<span>المباشرة</span><span class="num">${esc(e.date_of_joining || "")}</span><span>نهاية التجربة</span><span class="num">${esc(e.final_confirmation_date || "—")}</span>
					<span>نهاية العقد</span><span><span class="num">${esc(e.contract_end_date || "—")}</span>${e.sahl_contract_years > 1 ? ` (كل ${esc(e.sahl_contract_years)} سنوات)` : ""}</span>
					${e.sahl_qiwa_status ? `<span>العقد في قوى</span><span>${esc(e.sahl_qiwa_status)}</span>` : ""}
					${p.options.salary_groups.length ? `<span>مجموعة الرواتب</span><span>${e.custom_salary_order ? `<a href="#/payroll/groups?g=${encodeURIComponent(e.custom_salary_order)}">${esc(e.custom_salary_order)}</a>` : "—"}</span>` : ""}<span>المدير</span><span>${e.reports_to ? `<a href="#/employee/${encodeURIComponent(e.reports_to)}">${esc(e.reports_to_name || e.reports_to)}</a>` : "—"}</span></div></section>
				<section class="card"><h2>هذا الشهر</h2><p class="sub">من سجلات الحضور</p>
					<div class="kv"><span>حاضر</span>${money(a.Present || 0)}<span>متأخر/خروج مبكر</span>${money(a.Late || 0)}<span>غائب</span>${money(a.Absent || 0)}<span>إجازة</span>${money(a["On Leave"] || 0)}</div>
					${p.sick ? `<p class="hint" style="margin-top:12px">الإجازة المرضية: <b class="num">${fmt(p.sick.used)}</b> يوماً في السنة المرضية التي بدأت <span class="num">${esc(p.sick.year_start)}</span> — المرحلة الحالية: ${p.sick.paid_fraction >= 1 ? "أجر كامل" : p.sick.paid_fraction > 0 ? "ثلاثة أرباع الأجر" : "بدون أجر"}</p>` : ""}</section>
			</div>
			${p.alerts.length ? `<section class="card"><h2 style="margin-bottom:12px">تنبيهات هذا الموظف</h2><div class="alert-list">${p.alerts.map((x) => `<div class="alert ${x.level}"><span class="dot"></span><div><div class="t">${esc(x.title)}</div><div class="s">${esc(x.detail)}</div></div></div>`).join("")}</div></section>` : ""}
			${A("leaves") ? `<section class="card"><h2>أرصدة الإجازات</h2><p class="sub">حسب التخصيصات الحالية</p>${balancesTable(p.balances)}</section>` : ""}`;
		} else if (tab === "data") {
			[body, after] = profileEditForm(p);
		} else if (tab === "salary") {
			[body, after] = profileSalary(p);
		} else if (tab === "leaves") {
			body = `<section class="card"><div class="head"><h2>الإجازات</h2><div class="actions">${p.can_edit ? `<button class="btn sm" id="bal-fix">تصحيح الرصيد</button>` : ""}<a class="btn sm primary" href="#/leaves/new?employee=${encodeURIComponent(e.name)}">+ طلب إجازة</a></div></div>
				${balancesTable(p.balances)}
				${p.balance_corrections.length ? `<details style="margin-top:12px"><summary style="cursor:pointer" class="hint">سجل تصحيحات الرصيد (${fmt(p.balance_corrections.length)})</summary>
					<ul class="fixes">${p.balance_corrections.map((c) => `<li>${esc(stripTags(c.content))}<small><span class="num">${esc(String(c.creation).slice(0, 16))}</span> · ${esc(c.owner)}</small></li>`).join("")}</ul></details>` : ""}
				<div class="table-wrap" style="margin-top:16px"><table class="t"><thead><tr><th>النوع</th><th>من</th><th>إلى</th><th class="n">الأيام</th><th>الحالة</th>${A("payroll") ? "<th>بدل الإجازة</th>" : ""}<th></th></tr></thead><tbody>
				${p.leaves.map((l) => { const [st, c] = LEAVE_STATUS[l.status] || [l.status, ""]; return `<tr><td>${esc(l.leave_type)}</td><td><span class="num">${esc(l.from_date)}</span></td><td><span class="num">${esc(l.to_date)}</span></td><td class="n">${money(l.total_leave_days)}</td><td>${pill(st, c)}</td>
					${A("payroll") ? `<td>${l.pay ? `${money(l.pay.amount)} ${l.pay.manual ? pill("قيد يدوي", "green") : l.pay.posted ? pill("مصروف", "green") : pill("مسودة في الحسابات", "violet")}` : l.annual && l.docstatus === 1 && l.status === "Approved" && p.can_edit ? `<button class="btn sm primary" data-pay="${esc(l.name)}">صرف بدل الإجازة</button>` : "—"}</td>` : ""}
					<td>${l.docstatus === 0 && l.status === "Open" && CAN("approve_leave") ? `<button class="btn sm primary" data-la="${esc(l.name)}" data-act="approve">اعتماد</button> <button class="btn sm danger" data-la="${esc(l.name)}" data-act="reject">رفض</button> ` : ""}${l.docstatus < 2 && l.status !== "Rejected" && l.status !== "Cancelled" ? `<a class="btn sm" href="#/leave/${encodeURIComponent(l.name)}">طباعة</a>` : ""}</td></tr>`; }).join("") || `<tr><td colspan="7" class="empty">لا توجد إجازات</td></tr>`}
				</tbody></table></div></section>`;
			after = () => {
				$$("[data-la]").forEach((b) => (b.onclick = async () => {
					const verb = b.dataset.act === "approve" ? "اعتماد" : "رفض";
					if (!confirm(`${verb} الإجازة؟`)) return;
					try {
						const r = await api("act_on_request", { doctype: "Leave Application", name: b.dataset.la, action: b.dataset.act }, true);
						toast([`تم ${verb} الإجازة`, ...(r.postponed || [])].join(" — "), false, r.postponed && r.postponed.length ? 9000 : 4000);
						show();
					}
					catch (err) { toast(err.message, true); }
				}));
				$$("[data-pay]").forEach((b) => (b.onclick = () => leavePayDialog(b.dataset.pay)));
				const fix = $("#bal-fix");
				if (fix) fix.onclick = () => balanceFixDialog(e);
				const auto = params.get("pay");
				if (auto && p.can_edit && p.leaves.some((l) => l.name === auto && !l.pay)) {
					history.replaceState(null, "", `#/employee/${encodeURIComponent(e.name)}?tab=leaves`);
					leavePayDialog(auto);
				}
			};
		} else if (tab === "advances") {
			body = `<section class="card"><div class="head"><h2>السلف</h2><a class="btn sm primary" href="#/advances/new?employee=${encodeURIComponent(e.name)}">+ سلفة</a></div>
				<div class="table-wrap" style="margin-top:12px"><table class="t"><thead><tr><th>التاريخ</th><th>الغرض</th><th class="n">المبلغ</th><th>خطة الخصم</th><th class="n">المخصوم</th><th class="n">المتبقي</th><th>الحالة</th><th></th></tr></thead><tbody>
				${p.advances.map((a) => { const [st, c] = ADV_STATUS[a.status] || [a.status, ""]; const plan = a.plan.length; return `<tr><td><span class="num">${esc(a.posting_date)}</span></td><td>${esc(a.purpose || "")}</td><td class="n">${money(a.advance_amount)}</td>
					<td>${plan ? a.plan.map((x) => `<span class="num">${fmt(x.amount)}</span> شهرياً <span class="num">${esc(x.from.slice(0, 7))} → ${esc(x.to.slice(0, 7))}</span>`).join("<br>") : `<span class="hint">خُصمت يدوياً أو لم تُحدَّد</span>`}</td>
					<td class="n">${plan ? money(a.deducted) : "—"}</td><td class="n">${plan ? money(a.remaining) : "—"}</td><td>${pill(st, c)}</td>
					<td>${a.docstatus === 0 && CAN("approve_advance") ? `<button class="btn sm primary" data-adv="${esc(a.name)}">اعتماد</button>` : ""}</td></tr>`; }).join("") || `<tr><td colspan="8" class="empty">لا توجد سلف</td></tr>`}
				</tbody></table></div></section>`;
			after = () => $$("[data-adv]").forEach((b) => (b.onclick = () => {
				const a = p.advances.find((x) => x.name === b.dataset.adv);
				advanceApproveDialog({ ...a, employee_name: e.employee_name }, show);
			}));
		} else if (tab === "slips") {
			body = `<section class="card"><h2 style="margin-bottom:12px">قسائم الرواتب</h2><div class="table-wrap"><table class="t"><thead><tr><th>الشهر</th><th class="n">المستحقات</th><th class="n">الاستقطاعات</th><th class="n">الصافي</th><th>الحالة</th></tr></thead><tbody>
				${p.slips.map((x) => `<tr><td><a href="#/slip/${encodeURIComponent(x.name)}">${esc(AR_MONTH.format(d(x.start_date)))}</a></td><td class="n">${money(x.gross_pay)}</td><td class="n">${money(x.total_deduction)}</td><td class="n"><b>${money(x.net_pay)}</b></td><td>${x.docstatus === 1 ? pill("معتمدة", "green") : pill("مسودة")}</td></tr>`).join("") || `<tr><td colspan="5" class="empty">لا توجد قسائم</td></tr>`}
				</tbody></table></div></section>`;
		} else if (tab === "files") {
			[body, after] = profileFiles(p);
		}
		return [head + body, after];
	}

	const IMG_EXT = ["jpg", "jpeg", "png", "gif", "webp"];
	const FILE_KIND = { pdf: "PDF", doc: "Word", docx: "Word", xls: "Excel", xlsx: "Excel", csv: "CSV", zip: "ZIP" };
	const fileSize = (b) => !b ? "—" : b < 1048576 ? `${fmt(Math.max(1, Math.round(b / 1024)))} ك.ب` : `${(b / 1048576).toFixed(1)} م.ب`;

	function profileFiles(p) {
		const e = p.employee;
		const card = (f) => {
			const ext = (f.file_name || f.file_url || "").split(".").pop().toLowerCase();
			const img = IMG_EXT.includes(ext);
			const kind = FILE_KIND[ext] || ext.toUpperCase().slice(0, 4) || "ملف";
			const url = /^\/(private\/)?files\//.test(f.file_url || "") ? esc(f.file_url) : "#";
			return `<div class="file">
				<a class="thumb" href="${url}" target="_blank" rel="noopener" tabindex="-1">${img ? `<img src="${url}" alt="" loading="lazy">` : `<span>${esc(kind)}</span>`}</a>
				<div class="meta"><a href="${url}" target="_blank" rel="noopener" title="${esc(f.file_name)}"><b>${esc(f.file_name || f.file_url)}</b></a>
					<small><span class="num">${esc(String(f.creation).slice(0, 10))}</span> · ${fileSize(f.file_size)}${f.attached_to_field === "image" ? " · صورة الموظف" : ""}</small></div>
				<div class="acts"><a class="btn sm" href="${url}" download>تنزيل</a>${p.can_edit && !f.attached_to_field ? `<button class="btn sm danger" data-del="${esc(f.name)}" aria-label="حذف ${esc(f.file_name)}">حذف</button>` : ""}</div>
			</div>`;
		};
		const render = (files) => files.length ? `<div class="files">${files.map(card).join("")}</div>` : `<div class="empty">لا توجد مرفقات لهذا الموظف</div>`;
		const body = `<section class="card"><div class="head"><div><h2>المرفقات</h2><p class="sub">الملفات المرفقة بملف الموظف: الهوية، العقد، الشهادات وغيرها</p></div>
			${p.can_edit ? `<label class="btn sm primary" style="cursor:pointer">+ رفع ملف<input type="file" id="f-up" multiple hidden></label>` : ""}</div>
			<div id="f-list" style="margin-top:12px"></div></section>`;
		const after = () => {
			const list = $("#f-list");
			const bind = (files) => {
				p.files = files;
				list.innerHTML = render(files);
				$$("[data-del]", list).forEach((b) => (b.onclick = async () => {
					const f = files.find((x) => x.name === b.dataset.del);
					if (!confirm(`حذف الملف «${f.file_name}»؟ لا يمكن التراجع.`)) return;
					try { bind(await api("delete_employee_file", { file: f.name }, true)); toast("تم حذف الملف"); }
					catch (err) { toast(err.message, true); }
				}));
			};
			bind(p.files);
			const up = $("#f-up");
			if (up) up.onchange = async () => {
				const picked = [...up.files];
				up.value = "";
				for (const file of picked) {
					try {
						const content = await new Promise((res, rej) => { const r = new FileReader(); r.onload = () => res(r.result); r.onerror = rej; r.readAsDataURL(file); });
						bind(await api("upload_employee_file", { employee: e.name, filename: file.name, content }, true));
						toast(`تم رفع «${file.name}»`);
					} catch (err) { toast(`${file.name}: ${err.message}`, true); }
				}
			};
		};
		return [body, after];
	}

	function balancesTable(rows) {
		const shown = rows.filter((b) => b.total || b.taken);
		if (!shown.length) return `<div class="empty">لا توجد أرصدة مخصصة</div>`;
		return `<div class="table-wrap"><table class="t"><thead><tr><th>نوع الإجازة</th><th class="n">المخصص</th><th class="n">المستخدم</th><th class="n">بانتظار الاعتماد</th><th class="n">المتبقي</th></tr></thead><tbody>
			${shown.map((b) => `<tr><td>${esc(b.leave_type)}</td><td class="n">${money(b.total)}</td><td class="n">${money(b.taken)}</td><td class="n">${money(b.pending)}</td><td class="n"><b>${money(b.remaining)}</b></td></tr>`).join("")}</tbody></table></div>`;
	}

	function profileEditForm(p) {
		const e = p.employee, o = p.options;
		const inp = (k, label, type = "text", extra = "") => `<label class="field">${label}<input name="${k}" type="${type}" value="${esc(e[k] || "")}" ${extra}></label>`;
		const sel = (k, label, options) => `<label class="field">${label}<select name="${k}"><option value="">—</option>${options.map((x) => { const [v, l] = Array.isArray(x) ? x : [x, x]; return `<option value="${esc(v)}" ${String(e[k] || "") === v ? "selected" : ""}>${esc(l)}</option>`; }).join("")}</select></label>`;
		const STATUS_AR = { Active: "على رأس العمل", Inactive: "غير نشط", Suspended: "موقوف", Left: "ترك العمل" };
		const html = `<form class="form-main" id="edit-form" style="max-width:none"><fieldset style="display:contents" ${p.can_edit ? "" : "disabled"}>
			<fieldset><legend>البيانات الشخصية</legend><div class="fields">
				${inp("first_name", "الاسم الأول")}${inp("last_name", "باقي الاسم")}
				${sel("gender", "الجنس", [["Male", "ذكر"], ["Female", "أنثى"]])}${inp("date_of_birth", "تاريخ الميلاد", "date")}
				${inp("custom_id_number", "رقم الهوية / الإقامة", "text", 'inputmode="numeric" maxlength="10" dir="ltr"')}${inp("custom_id_expiration_date", "انتهاء الهوية / الإقامة", "date")}
				${sel("custom_nationality", "الجنسية", o.nationalities)}${inp("cell_number", "الجوال", "text", 'dir="ltr"')}${inp("personal_email", "البريد الشخصي", "email", 'dir="ltr"')}
			</div></fieldset>
			<fieldset><legend>العمل</legend><div class="fields">
				${sel("department", "القسم", o.departments.map((x) => [x, x.replace(/ - [^-]+$/, "")]))}${sel("designation", "المسمى الوظيفي", o.designations)}
				${sel("grade", "الفئة", o.grades.map((g) => [g.grade, `${g.grade} (${CATEGORY[g.category]})`]))}
				<label class="field" style="position:relative">المدير المباشر<input id="mgr" autocomplete="off" value="${esc(e.reports_to_name || "")}" placeholder="ابحث بالاسم"><div class="suggest" id="mgr-list" hidden></div></label>
				${inp("date_of_joining", "تاريخ المباشرة", "date")}${inp("final_confirmation_date", "نهاية فترة التجربة", "date")}
				${o.salary_groups.length ? sel("custom_salary_order", "مجموعة الرواتب", o.salary_groups) : ""}
			</div></fieldset>
			<fieldset><legend>العقد</legend><div class="fields">
				${inp("sahl_contract_years", "مدة العقد (سنوات)", "number", 'min="1" max="10"')}
				${inp("sahl_contract_start", "بداية العقد", "date")}
				${inp("contract_end_date", "نهاية العقد", "date")}
			</div><p class="hint">العقد يتجدد كل «مدة العقد». عند تغيير المدة أو البداية يُحسب تاريخ النهاية تلقائياً (البداية الفارغة = تاريخ المباشرة).
				${e.sahl_qiwa_status ? `<br>في قوى: ${esc(e.sahl_qiwa_status)} · عقد رقم <span class="num">${esc(e.sahl_qiwa_contract_id || "—")}</span> · ${esc(e.sahl_qiwa_contract_type || "")} · آخر تحديث <span class="num">${esc(e.sahl_qiwa_updated || "—")}</span>` : "<br>لا توجد بيانات من قوى بعد (تُستورد من صفحة العقود)."}</p></fieldset>
			<fieldset><legend>التأمينات الاجتماعية</legend><div class="fields">
				${sel("sahl_gosi_group", "مجموعة التأمينات", Object.entries(GROUP))}
				<label class="check" style="align-self:end;min-height:44px"><input type="checkbox" name="custom_is_old_gosi" ${e.custom_is_old_gosi ? "checked" : ""}> مسجّل قبل 3 يوليو 2024</label>
			</div></fieldset>
			<fieldset><legend>الحالة الوظيفية</legend><div class="fields">
				${sel("status", "الحالة", o.statuses.map((x) => [x, STATUS_AR[x] || x]))}
				${inp("resignation_letter_date", "تاريخ تقديم الاستقالة", "date")}${inp("relieving_date", "آخر يوم عمل", "date")}
			</div><p class="hint">آخر يوم عمل يُستخدم لحساب راتب وتأمينات الشهر الأخير.</p></fieldset>
			${p.can_edit ? `<div class="form-foot"><button class="btn primary" type="submit">حفظ التعديلات</button><a class="btn" href="#/employee/${encodeURIComponent(e.name)}">إلغاء</a></div>` : `<p class="hint">تعديل البيانات لمدير الموارد البشرية فقط.</p>`}
		</fieldset></form>`;
		return [html, () => {
			const form = $("#edit-form");
			let reportsTo = e.reports_to || "";
			bindEmpSearch($("#mgr"), $("#mgr-list"), (x) => { reportsTo = x ? x.name : ""; });
			form.onsubmit = async (ev) => {
				ev.preventDefault();
				const data = Object.fromEntries(new FormData(form));
				data.custom_is_old_gosi = form.custom_is_old_gosi.checked ? 1 : 0;
				data.reports_to = $("#mgr").value.trim() ? reportsTo : "";
				if (data.status === "Left" && !data.relieving_date) { toast("أدخل آخر يوم عمل", true); return; }
				try {
					const r = await api("update_employee", { name: e.name, data: JSON.stringify(data) }, true);
					toast(r.changed.length ? `تم حفظ ${r.changed.length} تعديل` : "لا توجد تغييرات");
					location.hash = `#/employee/${encodeURIComponent(e.name)}`;
				} catch (err) { toast(err.message, true); }
			};
		}];
	}

	function profileSalary(p) {
		const e = p.employee, s = p.salary || {};
		const html = `<div class="grid two">
			<section class="card"><h2>تغيير الراتب</h2><p class="sub">يُسجَّل راتب جديد من التاريخ المختار، ويبقى الراتب السابق للأشهر قبله.</p>
				<form id="sal-form" class="fields money" style="grid-template-columns:repeat(auto-fit,minmax(140px,1fr))"><fieldset style="display:contents" ${p.can_edit ? "" : "disabled"}>
					<label class="field">يسري من<input type="date" name="from_date" required value="${esc(nextMonth())}"></label>
					<label class="field money">الأساسي<input name="basic" inputmode="decimal" value="${esc(s.base || "")}" required></label>
					<label class="field money">السكن<input name="housing" inputmode="decimal" value="${esc(s.custom_housing || 0)}"></label>
					<label class="field money">النقل<input name="transport" inputmode="decimal" value="${esc(s.custom_transportation || 0)}"></label>
					<label class="field money">بدلات أخرى<input name="other" inputmode="decimal" value="${esc(s.variable || 0)}"></label>
					${p.can_edit ? `<button class="btn primary" type="submit" style="align-self:end">حفظ الراتب الجديد</button>` : ""}
				</fieldset></form><p class="hint" id="sal-diff"></p>${p.can_edit ? "" : `<p class="hint">تغيير الراتب لمدير الموارد البشرية فقط.</p>`}</section>
			<section class="card"><h2>سجل الرواتب</h2><p class="sub">كل تغيير وتاريخ سريانه</p>
				<div class="table-wrap"><table class="t"><thead><tr><th>من</th><th class="n">الأساسي</th><th class="n">السكن</th><th class="n">النقل</th><th class="n">أخرى</th><th class="n">الإجمالي</th></tr></thead><tbody>
				${p.salary_history.map((h) => `<tr><td><span class="num">${esc(h.from_date)}</span></td><td class="n">${money(h.base)}</td><td class="n">${money(h.custom_housing)}</td><td class="n">${money(h.custom_transportation)}</td><td class="n">${money(h.variable)}</td><td class="n"><b>${money(h.total)}</b></td></tr>`).join("") || `<tr><td colspan="6" class="empty">لا يوجد</td></tr>`}
				</tbody></table></div></section></div>`;
		return [html, () => {
			const form = $("#sal-form"), diff = $("#sal-diff");
			const total = () => ["basic", "housing", "transport", "other"].reduce((a, k) => a + num(form[k].value), 0);
			const upd = () => { const t = total(), old = num(s.total); diff.innerHTML = `الإجمالي الجديد <b class="num">${fmt(t)}</b>${old ? ` (الفرق <span class="num">${t - old >= 0 ? "+" : ""}${fmt(t - old)}</span>)` : ""}`; };
			form.oninput = upd; upd();
			form.onsubmit = async (ev) => {
				ev.preventDefault();
				const data = Object.fromEntries(new FormData(form));
				if (!confirm(`تسجيل راتب جديد بإجمالي ${fmt(total())} ريال من ${data.from_date}؟`)) return;
				try {
					const r = await api("change_salary", { employee: e.name, data: JSON.stringify(data) }, true);
					toast(r.draft_slips.length ? `تم. توجد ${r.draft_slips.length} قسيمة مسودة تشمل التاريخ: احذفها وأعد إنشاءها` : "تم تسجيل الراتب الجديد");
					show();
				} catch (err) { toast(err.message, true); }
			};
		}];
	}

	// ------------------------------------------------------------ new leave
	async function viewNewLeave(params) {
		const f = { employee: params.get("employee") || "", leave_type: "", from_date: S.boot.today, to_date: S.boot.today, half_day: false, reason: "" };
		let ctx = null, empName = "";
		if (f.employee) { ctx = await api("leave_context", { employee: f.employee }); empName = ctx.employee_name; }
		const html = `
		<div class="head"><div><h1>طلب إجازة</h1><p>الرصيد ومرحلة الإجازة المرضية تظهر قبل الحفظ</p></div></div>
		<div class="form-layout">
			<form class="form-main" id="lv-form" novalidate>
				<div class="fields">
					<label class="field" style="position:relative">الموظف<input id="emp" autocomplete="off" value="${esc(empName)}" placeholder="ابحث بالاسم أو الرقم"><div class="suggest" id="emp-list" hidden></div></label>
					<label class="field">نوع الإجازة<select name="leave_type" id="lt"><option value="">اختر الموظف أولاً</option></select></label>
					<label class="field">من<input type="date" name="from_date" value="${esc(f.from_date)}"></label>
					<label class="field">إلى<input type="date" name="to_date" value="${esc(f.to_date)}"></label>
				</div>
				<label class="check"><input type="checkbox" name="half_day"> نصف يوم (لإجازة يوم واحد)</label>
				<label class="field">السبب / ملاحظة<input name="reason" placeholder="اختياري"></label>
				<div class="form-foot">
					${CAN("approve_leave") ? `<button class="btn primary" type="submit" data-approve="1">حفظ واعتماد</button>` : ""}
					<button class="btn" type="submit" data-approve="0">حفظ كطلب بانتظار الاعتماد</button>
					<a class="btn" href="#/requests">إلغاء</a>
				</div>
			</form>
			<div class="form-side"><section class="card" id="lv-info"><div class="empty">اختر الموظف ونوع الإجازة</div></section></div>
		</div>`;
		return [html, () => {
			const form = $("#lv-form"), lt = $("#lt"), info = $("#lv-info");
			let timer;
			const fillTypes = () => {
				if (!ctx) { lt.innerHTML = `<option value="">اختر الموظف أولاً</option>`; return; }
				lt.innerHTML = `<option value="">اختر</option>` + ctx.types.map((t) => `<option value="${esc(t.name)}" ${t.name === f.leave_type ? "selected" : ""}>${esc(t.name)}${t.allocated ? ` — المتبقي ${fmt(t.remaining)}` : t.is_lwp ? " — بدون راتب" : ""}</option>`).join("");
			};
			const paintInfo = () => {
				if (!ctx || !f.leave_type) { info.innerHTML = `<div class="empty">اختر الموظف ونوع الإجازة</div>`; return; }
				const t = ctx.types.find((x) => x.name === f.leave_type) || {};
				const s = ctx.sick;
				const a = ctx.annual;
				const after = t.allocated && ctx.days != null ? t.remaining - (a && a.extra_days > 0 && a.paid_days > 0 && f.split !== false ? a.paid_days : ctx.days) : null;
				info.innerHTML = `<h2 style="margin-bottom:12px">${esc(ctx.employee_name)}</h2>
					<div class="kv"><span>عدد الأيام</span><b class="num">${ctx.days == null ? "—" : fmt(ctx.days)}</b>
					${t.allocated ? `<span>الرصيد الحالي</span><span class="num">${fmt(t.remaining)}</span><span>الرصيد بعد الإجازة</span><b class="num" style="color:${after < 0 ? "var(--red)" : "inherit"}">${after == null ? "—" : fmt(after)}</b>` : `<span>الرصيد</span><span>${t.is_lwp ? "إجازة بدون راتب — تُخصم من الراتب" : "غير مخصص لهذا الموظف"}</span>`}
					<span>المعتمِد</span><span>${esc(ctx.approver || "أنت")}</span></div>
					${s ? `<div class="alert medium" style="margin-top:14px"><span class="dot"></span><div><div class="t">إجازة مرضية — المادة 117</div>
						<div class="s">استخدم <b class="num">${fmt(s.used_before)}</b> يوماً منذ <span class="num">${esc(s.year_start)}</span>. هذه الإجازة: <b class="num">${fmt(s.full)}</b> بأجر كامل، <b class="num">${fmt(s.partial)}</b> بثلاثة أرباع، <b class="num">${fmt(s.unpaid)}</b> بدون أجر. المحرك يطبّقها تلقائياً في الراتب.</div></div></div>` : ""}
					${annualBox(ctx.annual)}
					${periodsBox(ctx.periods || [])}
					${ctx.overlaps.length ? `<div class="err-box" style="margin-top:14px">تتداخل مع: ${ctx.overlaps.map((o) => `${esc(o.leave_type)} (${esc(o.from_date)} → ${esc(o.to_date)})`).join("، ")}</div>` : ""}
					${after != null && after < 0 && !ctx.annual ? `<div class="err-box" style="margin-top:14px">الأيام أكثر من الرصيد المتبقي</div>` : ""}`;
			};
			const periodsBox = (ps) => {
				const missing = ps.find((p) => p.needs && !p.allocation);
				if (missing && ps.length > 1) {
					const last = ps.filter((p) => p.allocation).pop();
					return `<div class="err-box" style="margin-top:14px">الإجازة تمتد إلى <span class="num">${esc(missing.from_date)}</span> ولا يوجد رصيد إجازات للفترة الجديدة بعد (الرصيد الحالي ينتهي <span class="num">${esc(last ? last.to_date : "")}</span>).
						<a href="#/leaves/year?year=${esc(missing.from_date.slice(0, 4))}">افتح الرصيد المستمر</a> أولاً، أو اجعل الإجازة تنتهي في <span class="num">${esc(last ? last.to_date : "")}</span> وسجّل الباقي لاحقاً.</div>`;
				}
				if (missing) return `<div class="err-box" style="margin-top:14px">لا يوجد رصيد لهذا النوع في هذه الفترة.</div>`;
				if (ps.length > 1) return `<div class="ok-box">تمتد الإجازة على فترتي رصيد (الرصيد السابق والرصيد المستمر)، فستُسجّل هذه المرة كطلبات متتالية: ${ps.map((p) => `<span class="num">${esc(p.from_date)} → ${esc(p.to_date)}</span>`).join("، ")}</div>`;
				return "";
			};
			const annualBox = (a) => {
				if (!a) return "";
				const split = a.extra_days > 0 && a.paid_days > 0;
				return `<div class="preview" style="margin-top:14px"><h2>راتب الإجازة</h2><div class="rows">
					<div class="row"><span>أيام مدفوعة من الرصيد</span><b class="num">${fmt(a.paid_days)}</b></div>
					${a.extra_days > 0 ? `<div class="row"><span>أيام بدون راتب (بعد نفاد الرصيد)</span><b class="num">${fmt(a.extra_days)}</b></div>` : ""}
					${a.amount != null ? `<div class="row small"><span>الراتب الشهري ÷ 30</span><b class="num">${fmt(a.daily)}</b></div>
					<div class="sep"></div>
					<div class="row big"><span>بدل الإجازة المقدّم</span><b class="num">${fmt(a.amount)}</b></div>` : ""}</div>
					<p>يُصرف قبل السفر من ملف الموظف بعد الاعتماد. قسيمة شهر الخروج تدفع أيام العمل فقط${a.worked_days ? ` (<span class="num">${fmt(a.worked_days)}</span> يوم قبل الإجازة)` : ""}.</p>
					${split ? `<label class="check" style="margin-top:8px"><input type="checkbox" id="lv-split" ${f.split !== false ? "checked" : ""}> تسجيل الأيام الزائدة تلقائياً كإجازة بدون راتب من <span class="num">${esc(addDays(a.paid_to, 1))}</span></label>` : ""}
					${a.extra_days > 0 && a.paid_days <= 0 ? `<div class="err-box" style="margin-top:8px">لا يوجد رصيد. اختر «إجازة بدون راتب» للمدة كلها.</div>` : ""}
				</div>`;
			};
			const refresh = () => {
				clearTimeout(timer);
				if (!f.employee) { ctx = null; fillTypes(); paintInfo(); return; }
				timer = setTimeout(async () => {
					try {
						ctx = await api("leave_context", { employee: f.employee, leave_type: f.leave_type, from_date: f.from_date, to_date: f.to_date, half_day: f.half_day ? 1 : 0 });
						fillTypes(); paintInfo();
					} catch (err) { toast(err.message, true); }
				}, 250);
			};
			bindEmpSearch($("#emp"), $("#emp-list"), (x) => { f.employee = x ? x.name : ""; if (x) refresh(); });
			info.addEventListener("change", (ev) => { if (ev.target.id === "lv-split") { f.split = ev.target.checked; paintInfo(); } });
			form.addEventListener("input", (ev) => {
				const t = ev.target;
				if (!t.name) return;
				f[t.name] = t.type === "checkbox" ? t.checked : t.value;
				if (t.name === "from_date" && f.to_date < f.from_date) { f.to_date = f.from_date; form.to_date.value = f.to_date; }
				if (t.name !== "reason") refresh();
			});
			form.onsubmit = async (ev) => {
				ev.preventDefault();
				const approve = ev.submitter && ev.submitter.dataset.approve === "1";
				if (!f.employee || !f.leave_type) { toast("اختر الموظف ونوع الإجازة", true); return; }
				if (ctx && ctx.overlaps.length) { toast("الإجازة تتداخل مع إجازة أخرى", true); return; }
				const a = ctx && ctx.annual;
				const split = !!(a && a.extra_days > 0 && a.paid_days > 0 && f.split !== false);
				if (a && a.extra_days > 0 && !split) { toast(a.paid_days > 0 ? "الأيام أكثر من الرصيد: فعّل التقسيم أو قصّر المدة" : "لا يوجد رصيد إجازة سنوية", true); return; }
				try {
					const r = await api("create_leave", { data: JSON.stringify({ ...f, half_day: f.half_day ? 1 : 0, approve: approve ? 1 : 0, split: split ? 1 : 0 }) }, true);
					const unpaid = r.parts.filter((x) => x.leave_type !== f.leave_type).reduce((s, x) => s + x.days, 0);
					toast([approve ? `تم اعتماد الإجازة (${fmt(r.days)} يوم${unpaid ? `، منها ${fmt(unpaid)} بدون راتب` : ""}${r.parts.length > 1 ? ` — سُجّلت في ${fmt(r.parts.length)} طلبات` : ""})` : "تم حفظ الطلب، وهو الآن في قائمة الطلبات", ...(r.postponed || [])].join(" — "), false, r.postponed && r.postponed.length ? 9000 : 4000);
					location.hash = `#/employee/${encodeURIComponent(f.employee)}?tab=leaves${approve && r.annual && A("manager") ? "&pay=" + encodeURIComponent(r.name) : ""}`;
				} catch (err) { toast(err.message, true); }
			};
			fillTypes(); paintInfo();
		}];
	}

	// ---------------------------------------------------------- new advance
	async function viewNewAdvance(params) {
		const f = { employee: params.get("employee") || "", amount: "", purpose: "", installments: 1, deduct_from: nextMonth().slice(0, 7), note: "" };
		let empName = "";
		if (f.employee) empName = (await api("leave_context", { employee: f.employee })).employee_name;
		const html = `
		<div class="head"><div><h1>سلفة</h1><p>عند الاعتماد يُنشأ خصم شهري من الراتب تلقائياً</p></div></div>
		<div class="form-layout">
			<form class="form-main" id="adv-form" novalidate>
				<div class="fields">
					<label class="field" style="position:relative">الموظف<input id="emp" autocomplete="off" value="${esc(empName)}" placeholder="ابحث بالاسم أو الرقم"><div class="suggest" id="emp-list" hidden></div></label>
					<label class="field money">المبلغ (ريال)<input name="amount" inputmode="decimal" placeholder="0"></label>
					<label class="field">الغرض<input name="purpose" placeholder="مثال: سلفة شخصية"></label>
					<label class="field">عدد الأقساط الشهرية<input name="installments" type="number" min="0" max="60" value="1"></label>
					<label class="field">يبدأ الخصم من شهر${monthInput("deduct_from", f.deduct_from)}</label>
					<label class="field">ملاحظة<input name="note" placeholder="اختياري، مثل جهة التعميد"></label>
				</div>
				<div class="form-foot">
					${CAN("approve_advance") ? `<button class="btn primary" type="submit" data-approve="1">حفظ واعتماد</button>` : ""}
					<button class="btn" type="submit" data-approve="0">حفظ كطلب بانتظار الاعتماد</button>
					<a class="btn" href="#/requests">إلغاء</a>
				</div>
			</form>
			<div class="form-side"><section class="preview" id="adv-prev"></section></div>
		</div>`;
		return [html, () => {
			const form = $("#adv-form"), prev = $("#adv-prev");
			const paint = () => {
				const a = num(f.amount), n = Math.max(0, Math.round(num(f.installments)));
				let range = "";
				if (n > 0 && f.deduct_from) {
					const [y, m] = f.deduct_from.split("-").map(Number);
					const end = new Date(y, m - 1 + n - 1, 1);
					range = `${AR_MONTH.format(new Date(y, m - 1, 1))} — ${AR_MONTH.format(end)}`;
				}
				prev.innerHTML = `<h2>خطة الخصم</h2><div class="rows">
					<div class="row"><span>مبلغ السلفة</span><b class="num">${fmt(a)}</b></div>
					<div class="row"><span>عدد الأقساط</span><b class="num">${fmt(n)}</b></div>
					<div class="sep"></div>
					<div class="row big"><span>القسط الشهري</span><b class="num">${n ? fmt(a / n) : "—"}</b></div>
					<div class="row small"><span>الفترة</span><b>${esc(range || "بدون خصم تلقائي")}</b></div></div>
					<p>الصرف الفعلي للمبلغ يتم من الحسابات. القسط يظهر في قسيمة كل شهر باسم «خصم السلف».</p>`;
			};
			bindEmpSearch($("#emp"), $("#emp-list"), (x) => { f.employee = x ? x.name : ""; });
			form.addEventListener("input", (ev) => { if (ev.target.name) { f[ev.target.name] = ev.target.value; paint(); } });
			form.onsubmit = async (ev) => {
				ev.preventDefault();
				const approve = ev.submitter && ev.submitter.dataset.approve === "1";
				if (!f.employee || num(f.amount) <= 0) { toast("اختر الموظف وأدخل المبلغ", true); return; }
				if (approve && !confirm(`اعتماد سلفة ${fmt(num(f.amount))} ريال؟`)) return;
				try {
					const r = await api("create_advance", { data: JSON.stringify({ ...f, deduct_from: f.deduct_from ? f.deduct_from + "-01" : "", approve: approve ? 1 : 0 }) }, true);
					toast(r.plan ? `تم الاعتماد: ${fmt(r.plan.monthly)} ريال شهرياً` : approve ? "تم اعتماد السلفة" : "تم حفظ الطلب");
					location.hash = `#/employee/${encodeURIComponent(f.employee)}?tab=advances`;
				} catch (err) { toast(err.message, true); }
			};
			paint();
		}];
	}

	// ------------------------------------------------------------ slip view
	async function viewSlip(name) {
		const s = await api("salary_slip_view", { name });
		const rows = (list) => list.map((r) => `<tr><td>${esc(r.component)}${r.additional ? " " + pill("إضافي", "violet") : ""}</td><td class="n">${r.full && r.full !== r.amount ? `<span class="hint num">${fmt(r.full)}</span>` : ""}</td><td class="n"><b>${money(r.amount)}</b></td></tr>`).join("") || `<tr><td colspan="3" class="empty">لا يوجد</td></tr>`;
		return `
		<div class="head"><div><h1>قسيمة راتب ${esc(AR_MONTH.format(d(s.start_date)))}</h1>
			<p><a href="#/employee/${encodeURIComponent(s.employee)}">${esc(s.employee_name)}</a> · <span class="num">${esc(s.employee)}</span> · ${esc(s.designation || "")} ${s.docstatus === 1 ? pill("معتمدة", "green") : pill("مسودة")}</p></div>
			<div class="actions"><button class="btn" type="button" data-print>طباعة</button></div></div>
		<div class="card"><div class="sum">
			<div><b class="num">${fmt(s.payable_days)}</b><span>أيام الراتب</span></div>
			<div><b class="num">${fmt(s.absent_days)}</b><span>غياب</span></div>
			<div><b class="num">${fmt(s.leave_without_pay)}</b><span>إجازة بدون راتب (أيام)</span></div>
			<div><b class="num">${fmt(s.late)}</b><span>خصم التأخير (أيام)</span></div>
			<div><b class="num">${s.gosi_days ? fmt(s.gosi_days) : "—"}</b><span>أيام التأمينات</span></div>
		</div>
		<p class="hint" style="margin-top:12px">${s.unified ? `الراتب = المبلغ الشهري ÷ 30 × أيام الراتب. التأمينات = (الأساسي + السكن) × ${fmt(s.gosi_rate)}% × أيام التأمينات ÷ 30، والغياب لا يُنقصها.` : "قسيمة من النظام السابق (قبل التطبيق الجديد)."}</p></div>
		<div class="grid two">
			<section class="card"><h2 style="margin-bottom:12px">المستحقات</h2><table class="t"><thead><tr><th>البند</th><th class="n">الشهري الكامل</th><th class="n">المستحق</th></tr></thead><tbody>${rows(s.earnings)}
				<tr><td><b>الإجمالي</b></td><td></td><td class="n"><b>${money(s.gross)}</b></td></tr></tbody></table></section>
			<section class="card"><h2 style="margin-bottom:12px">الاستقطاعات</h2><table class="t"><thead><tr><th>البند</th><th></th><th class="n">المبلغ</th></tr></thead><tbody>${rows(s.deductions)}
				<tr><td><b>الإجمالي</b></td><td></td><td class="n"><b>${money(s.total_deduction)}</b></td></tr></tbody></table></section>
		</div>
		<div class="preview"><div class="row big"><span>صافي الراتب</span><b class="num">${fmt(s.net)} ريال</b></div></div>
		${slipPrint(s)}`;
	}

	// Printed slip: an A4 page of its own, shown only when printing.
	function slipPrint(s) {
		const p = s.print || {};
		const m = (v) => `<span class="num">${Number(v || 0).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>`;
		const info = [
			["اسم الموظف", esc(s.employee_name)], ["الرقم الوظيفي", `<span class="num">${esc(s.employee)}</span>`],
			["رقم الهوية / الإقامة", `<span class="num">${esc(p.id_number || "—")}</span>`], ["الجنسية", esc(p.nationality || "—")],
			["المسمى الوظيفي", esc(s.designation || "—")], ["القسم", esc(s.department || "—")],
			["تاريخ المباشرة", `<span class="num">${esc(p.joining || "—")}</span>`], ["فترة الراتب", `<span class="num">${esc(s.start_date)}</span> إلى <span class="num">${esc(s.end_date)}</span>`],
			...(p.bank || p.account ? [["البنك", esc(p.bank || "—")], ["رقم الحساب / الآيبان", `<span class="num">${esc(p.account || "—")}</span>`]] : []),
		];
		const side = (title, list, total, label) => {
			const n = Math.max(s.earnings.length, s.deductions.length, 1);
			const body = list.map((r) => `<tr><td>${esc(r.component)}</td><td class="n">${m(r.amount)}</td></tr>`);
			while (body.length < n) body.push(`<tr><td>&nbsp;</td><td></td></tr>`);
			return `<table><thead><tr><th>${title}</th><th class="n">المبلغ (ريال)</th></tr></thead><tbody>${body.join("")}</tbody>
				<tfoot><tr><td>${label}</td><td class="n">${m(total)}</td></tr></tfoot></table>`;
		};
		return `<article class="slip-print" aria-hidden="true">
			${s.docstatus !== 1 ? `<div class="sp-draft">مسودة</div>` : ""}
			<header class="sp-head">
				<div><div class="sp-co">${esc(p.company || "")}</div>${p.tax_id ? `<div class="sp-muted">الرقم الضريبي <span class="num">${esc(p.tax_id)}</span></div>` : ""}
					<h1>قسيمة راتب شهر ${esc(AR_MONTH.format(d(s.start_date)))}</h1></div>
				${p.logo ? `<img src="${esc(p.logo)}" alt="">` : ""}
			</header>
			<div class="sp-info">${info.map(([k, v]) => `<div><span>${k}</span><b>${v}</b></div>`).join("")}</div>
			<div class="sp-days">
				<div><span>أيام الراتب</span><b class="num">${fmt(s.payable_days)}</b></div>
				<div><span>أيام الغياب</span><b class="num">${fmt(s.absent_days)}</b></div>
				<div><span>إجازة بدون راتب</span><b class="num">${fmt(s.leave_without_pay)}</b></div>
				<div><span>خصم التأخير (أيام)</span><b class="num">${fmt(s.late)}</b></div>
			</div>
			<div class="sp-tables">${side("المستحقات", s.earnings, s.gross, "إجمالي المستحقات")}${side("الاستقطاعات", s.deductions, s.total_deduction, "إجمالي الاستقطاعات")}</div>
			<div class="sp-net"><div><span>صافي الراتب</span><b>${m(s.net)} ريال</b></div><p>${esc(p.net_words || "")}</p></div>
			<div class="sp-sign"><div>الموارد البشرية</div><div>الإدارة المالية</div><div>استلمت راتبي كاملاً — توقيع الموظف</div></div>
			<footer class="sp-foot"><span class="num">${esc(s.name)}</span><span>طُبعت بواسطة ${esc(p.printed_by || "")} في <span class="num">${esc(p.printed_on || "")}</span></span></footer>
		</article>`;
	}

	// ---------------------------------------------------------- payroll run
	async function loadRun(month) {
		const box = $("#run");
		if (!box) return;
		let x;
		try { x = await api("payroll_groups", { company: S.company, month }); }
		catch (e) { box.innerHTML = `<div class="err-box">${esc(e.message)}</div>`; return; }
		const label = (g) => (g === "__none__" ? "بدون مجموعة" : g);
		box.innerHTML = `<div class="head"><div><h2>تشغيل رواتب ${esc(AR_MONTH.format(d(month)))}</h2>
			<p class="sub" style="margin:2px 0 0">حسب مجموعات الرواتب. «إنشاء القسائم» يُنشئ مسودات لمن ليس له قسيمة فقط، و«اعتماد القسائم» يعتمدها ويُنشئ قيد الرواتب المستحقة في الحسابات.</p></div>
			<div class="actions"><a class="btn sm" href="#/payroll/groups">إدارة المجموعات</a><button class="btn sm" id="run-refresh">تحديث</button></div></div>
			${x.days_left ? `<div class="err-box" style="margin-top:12px">الشهر لم ينتهِ بعد: إنشاء القسائم متاح في آخر يوم من الشهر (بعد <span class="num">${fmt(x.days_left)}</span> يوم)، لأن الأيام التي لم يُسجَّل حضورها تُحسب غياباً وتُخصم.${x.groups.some((g) => g.draft || g.submitted) ? " القسائم الموجودة لهذا الشهر أُنشئت مبكراً: راجعها قبل الاعتماد." : ""}</div>` : ""}
			<div class="table-wrap" style="margin-top:12px"><table class="t"><thead><tr><th>المجموعة</th><th class="n">الموظفون</th><th class="n">بدون قسيمة</th><th class="n">مسودة</th><th class="n">معتمدة</th><th></th></tr></thead><tbody>
			${x.groups.map((g) => `<tr><td><b>${esc(label(g.group))}</b>${g.queued ? " " + pill("قيد التنفيذ في الخلفية", "violet") : ""}</td>
				<td class="n">${money(g.employees)}</td><td class="n">${g.missing ? `<b class="num" style="color:var(--red)">${fmt(g.missing)}</b>` : money(0)}</td>
				<td class="n">${money(g.draft)}</td><td class="n">${money(g.submitted)}</td>
				<td style="white-space:nowrap">${g.missing && !x.days_left && CAN("run_payroll") ? `<button class="btn sm" data-run="create" data-g="${esc(g.group)}" data-n="${g.missing}">إنشاء القسائم</button>` : ""}
				${g.draft && A("manager") ? `<button class="btn sm primary" data-run="submit" data-g="${esc(g.group)}" data-n="${g.draft}">اعتماد القسائم</button>` : ""}
				${!g.missing && !g.draft ? pill("مكتملة", "green") : ""}</td></tr>`).join("") || `<tr><td colspan="6" class="empty">لا يوجد موظفون برواتب</td></tr>`}
			</tbody></table></div>`;
		$("#run-refresh").onclick = () => show();
		$$("[data-run]", box).forEach((b) => (b.onclick = async () => {
			const create = b.dataset.run === "create";
			const msg = create
				? `إنشاء ${b.dataset.n} قسيمة مسودة لمجموعة «${label(b.dataset.g)}»؟ يمكن مراجعتها قبل الاعتماد.`
				: `اعتماد ${b.dataset.n} قسيمة لمجموعة «${label(b.dataset.g)}»؟ سيُنشأ قيد الرواتب في الحسابات، ولا يمكن التراجع إلا بإلغاء القسائم.`;
			if (!confirm(msg)) return;
			b.disabled = true;
			try {
				const r = await api(create ? "create_payroll" : "submit_payroll", { company: S.company, month, group: b.dataset.g }, true);
				const bg = Number(b.dataset.n) > 30;
				toast(bg ? "بدأ التنفيذ في الخلفية — اضغط «تحديث» بعد دقائق" : create ? `تم إنشاء ${fmt(r.employees)} قسيمة` : `تم اعتماد ${fmt(r.slips)} قسيمة`);
				show();
			} catch (e) { toast(e.message, true); b.disabled = false; }
		}));
	}

	// ------------------------------------------------------------ contracts
	const QIWA_KIND = { active: ["ساري", "green"], ended: ["منتهٍ", "red"], pending: ["بانتظار", "violet"], "": ["—", ""] };
	const ISSUE = { ended: "العقد منتهٍ في قوى والموظف على رأس العمل", pending: "العقد غير موثّق بعد في قوى", left_active: "الموظف ترك العمل والعقد ساري في قوى" };

	async function viewContracts() {
		const x = await api("contracts_overview", { company: S.company });
		const empLink = (r) => `<a href="#/employee/${encodeURIComponent(r.name || r.employee)}?tab=data"><b>${esc(r.employee_name)}</b></a> <small class="num" style="color:var(--muted)">${esc(r.name || r.employee)}</small>`;
		const yearsTxt = Object.entries(x.years).sort().map(([y, n]) => `<span class="num">${fmt(n)}</span> بعقد ${y === "1" ? "سنة" : y === "2" ? "سنتين" : y + " سنوات"}`).join(" · ");
		const html = `
		<div class="head"><div><h1>العقود</h1><p>${yearsTxt || "—"}${x.imported ? ` · آخر استيراد من قوى <span class="num">${esc(x.imported.slice(0, 16))}</span>` : " · لم يُستورد ملف قوى بعد"}</p></div></div>
		<div class="grid kpi">
			<div class="card"><div class="hint">على رأس العمل</div><b class="num" style="font-size:26px">${fmt(x.active)}</b></div>
			<div class="card"><div class="hint">تنتهي خلال 60 يوماً</div><b class="num" style="font-size:26px">${fmt(x.ending.length)}</b></div>
			<div class="card"><div class="hint">منتهية في قوى</div><b class="num" style="font-size:26px;color:${x.ended_in_qiwa.length ? "var(--red)" : "inherit"}">${fmt(x.ended_in_qiwa.length)}</b></div>
			<div class="card"><div class="hint">بدون تاريخ انتهاء</div><b class="num" style="font-size:26px">${fmt(x.no_end)}</b></div>
		</div>
		${x.can_edit ? `<section class="card"><h2>استيراد ملف قوى</h2>
			<p class="sub">صدّر ملف العقود من قوى وارفعه كما هو (Excel أو CSV). لتحديد مدة العقد أضف في الملف عموداً باسم «مدة العقد» فيه 1 أو 2 أو 3، ولتاريخ بداية مختلف عن المباشرة عموداً باسم «بداية العقد». تُعرض النتيجة للمراجعة قبل الحفظ.</p>
			<div class="toolbar"><input type="file" id="q-file" accept=".xlsx,.csv" aria-label="ملف قوى"><button class="btn primary" id="q-check" disabled>مراجعة الملف</button></div>
			<div id="q-out"></div></section>` : ""}
		${x.ended_in_qiwa.length ? `<section class="card"><h2>منتهية في قوى والموظف على رأس العمل</h2><p class="sub">جدّد العقد في قوى، أو حدّث حالة الموظف إن كان قد ترك العمل.</p>
			<div class="table-wrap"><table class="t"><tbody>${x.ended_in_qiwa.map((r) => `<tr><td>${empLink(r)}</td><td>${esc(r.qiwa)}</td></tr>`).join("")}</tbody></table></div></section>` : ""}
		<section class="card"><h2>تنتهي خلال 60 يوماً</h2><p class="sub">تتجدد تلقائياً في يوم انتهائها لمدة العقد نفسها، ما لم تُغيّر حالة الموظف</p>
			<div class="table-wrap"><table class="t"><thead><tr><th>الموظف</th><th>تاريخ الانتهاء</th><th class="n">مدة العقد</th><th>حالة قوى</th></tr></thead><tbody>
			${x.ending.map((r) => `<tr><td>${empLink(r)}</td><td><span class="num">${esc(r.end)}</span></td><td class="n">${money(r.years)}</td><td>${esc(r.qiwa || "—")}</td></tr>`).join("") || `<tr><td colspan="4" class="empty">لا يوجد</td></tr>`}
			</tbody></table></div></section>`;
		return [html, () => {
			const file = $("#q-file");
			if (!file) return;
			let payload = null;
			const read = (f) => new Promise((ok, bad) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = bad; r.readAsDataURL(f); });
			file.onchange = async () => {
				const f = file.files[0];
				$("#q-check").disabled = !f;
				payload = f ? { filename: f.name, content: await read(f), company: S.company } : null;
			};
			$("#q-check").onclick = async () => {
				if (!payload) return;
				const out = $("#q-out");
				out.innerHTML = `<div class="loading">جارٍ قراءة الملف…</div>`;
				try { renderQiwa(out, await api("qiwa_preview", payload, true), payload); }
				catch (err) { out.innerHTML = `<div class="err-box">${esc(err.message)}</div>`; }
			};
		}];
	}

	function renderQiwa(out, m, payload) {
		const issues = m.rows.filter((r) => r.issue);
		const partTime = m.rows.filter((r) => !r.full_time);
		const ends = m.rows.filter((r) => r.new_end);
		const has = (c) => m.columns.includes(c);
		const empCell = (r) => `<a href="#/employee/${encodeURIComponent(r.employee)}?tab=data"><b>${esc(r.employee_name)}</b></a> <small class="num" style="color:var(--muted)">${esc(r.employee)}</small>`;
		const table = (rows, head, cells) => `<div class="table-wrap"><table class="t"><thead><tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr></thead><tbody>${rows.map((r) => `<tr>${cells(r)}</tr>`).join("")}</tbody></table></div>`;
		out.innerHTML = `
			<div class="sum" style="margin:14px 0">
				<div><b class="num">${fmt(m.total)}</b><span>موظف في الملف</span></div>
				<div><b class="num">${fmt(m.rows.length)}</b><span>طابقوا موظفين في الشركة</span></div>
				<div><b class="num" style="color:${issues.length ? "var(--red)" : "inherit"}">${fmt(issues.length)}</b><span>اختلاف في الحالة</span></div>
				<div><b class="num">${fmt(m.missing.length)}</b><span>غير موجودين في النظام</span></div>
				<div><b class="num">${fmt(m.not_in_file.length)}</b><span>على رأس العمل وليسوا في الملف</span></div>
			</div>
			${m.other_company ? `<p class="hint">${fmt(m.other_company)} موظف في الملف يتبعون شركة أخرى في النظام، ولن يُحدَّثوا من هنا.</p>` : ""}
			<p class="hint">${has("years") ? `عمود «مدة العقد» موجود: سيُحسب تاريخ الانتهاء لـ <b class="num">${fmt(ends.length)}</b> موظف.` : "لا يوجد عمود «مدة العقد» في الملف: ستُحفظ بيانات قوى فقط، وتبقى المدة وتاريخ الانتهاء كما هما."}</p>
			${issues.length ? `<h2 style="margin:16px 0 8px">اختلاف بين قوى والنظام</h2>${table(issues, ["الموظف", "في النظام", "في قوى", "الملاحظة"], (r) => `<td>${empCell(r)}</td><td>${r.emp_status === "Active" ? "على رأس العمل" : esc(r.emp_status)}</td><td>${pill(r.qiwa_status || "—", QIWA_KIND[r.kind][1])}</td><td>${esc(ISSUE[r.issue])}</td>`)}` : ""}
			${ends.length ? `<details style="margin-top:12px"><summary style="cursor:pointer"><b>تواريخ الانتهاء الجديدة (${fmt(ends.length)})</b></summary>${table(ends, ["الموظف", "المدة", "البداية", "الانتهاء الحالي", "الانتهاء الجديد"], (r) => `<td>${empCell(r)}</td><td class="num">${fmt(r.years)}</td><td class="num">${esc(r.start || "المباشرة")}</td><td class="num">${esc(r.end || "—")}</td><td class="num"><b>${esc(r.new_end)}</b></td>`)}</details>` : ""}
			${partTime.length ? `<details style="margin-top:12px"><summary style="cursor:pointer"><b>عقود ليست بدوام كامل (${fmt(partTime.length)})</b></summary>${table(partTime, ["الموظف", "نوع العقد"], (r) => `<td>${empCell(r)}</td><td>${esc(r.type)}</td>`)}</details>` : ""}
			${m.missing.length ? `<details style="margin-top:12px"><summary style="cursor:pointer"><b>في قوى وغير موجودين في النظام (${fmt(m.missing.length)})</b></summary>${table(m.missing, ["الاسم في قوى", "رقم الهوية", "حالة العقد"], (r) => `<td>${esc(r.name)}</td><td class="num">${esc(r.id)}</td><td>${esc(r.status)}</td>`)}</details>` : ""}
			${m.not_in_file.length ? `<details style="margin-top:12px"><summary style="cursor:pointer"><b>على رأس العمل وليسوا في ملف قوى (${fmt(m.not_in_file.length)})</b></summary>${table(m.not_in_file, ["الموظف", "رقم الهوية في النظام"], (r) => `<td><a href="#/employee/${encodeURIComponent(r.name)}?tab=data">${esc(r.employee_name)}</a></td><td class="num">${esc(r.custom_id_number || "—")}</td>`)}</details>` : ""}
			<div class="form-foot"><button class="btn primary" id="q-apply" ${m.rows.length ? "" : "disabled"}>حفظ بيانات قوى لـ ${fmt(m.rows.length)} موظف</button></div>`;
		$("#q-apply").onclick = async (ev) => {
			if (!confirm(`حفظ بيانات العقد من قوى لـ ${m.rows.length} موظف${ends.length ? ` وتحديث تاريخ الانتهاء لـ ${ends.length}` : ""}؟`)) return;
			ev.target.disabled = true;
			try {
				const r = await api("qiwa_apply", payload, true);
				toast(`تم تحديث ${fmt(r.updated)} موظف${r.end_dates ? ` و${fmt(r.end_dates)} تاريخ انتهاء` : ""}`);
				show();
			} catch (err) { toast(err.message, true); ev.target.disabled = false; }
		};
	}

	// -------------------------------------------------------- salary groups
	const groupLabel = (g) => (g === "__none__" ? "بدون مجموعة" : g);

	async function viewGroups(params) {
		const x = await api("salary_groups", { company: S.company });
		if (!x.enabled) return `<div class="card empty">مجموعات الرواتب غير مفعّلة في هذا النظام</div>`;
		const cur = params.get("g") || (x.groups.find((g) => g.active) || x.groups[0]).name;
		const showAll = params.get("all") === "1";
		const g = x.groups.find((r) => r.name === cur) || { name: cur, active: 0, other: 0 };
		const members = await api("group_members", { group: cur, company: S.company, include_inactive: showAll ? 1 : 0 });
		const link = (name, all = showAll) => `#/payroll/groups?g=${encodeURIComponent(name)}${all ? "&all=1" : ""}`;
		const others = x.groups.filter((r) => r.name !== cur);
		const edit = x.can_edit;
		const html = `
		<div class="head"><div><h1>مجموعات الرواتب</h1><p>كل مجموعة تُشغَّل رواتبها معاً من صفحة <a href="#/payroll">الرواتب</a>. نقل الموظف يسري من الدفعة القادمة، والقسائم المنشأة تبقى في دفعتها.</p></div>
			<div class="actions">${edit ? `<button class="btn primary" id="g-new">+ مجموعة جديدة</button>` : ""}</div></div>
		<div class="grid aside">
			<section class="card"><h2>المجموعات</h2>
				<nav class="grp-list" aria-label="المجموعات">${x.groups.map((r) => `<a href="${link(r.name, false)}" ${r.name === cur ? 'aria-current="page"' : ""}>
					<span>${esc(groupLabel(r.name))}</span><small class="num">${fmt(r.active)}</small></a>`).join("")}</nav>
				<p class="hint" style="margin-top:10px">العدد = الموظفون على رأس العمل في الشركة المختارة.</p></section>
			<section class="card">
				<div class="head" style="margin-bottom:12px"><div><h2>${esc(groupLabel(cur))}</h2>
					<p class="sub" style="margin:2px 0 0"><span class="num">${fmt(g.active)}</span> على رأس العمل${g.other ? ` · <span class="num">${fmt(g.other)}</span> غير نشط أو ترك العمل` : ""}${g.other_company ? ` · <span class="num">${fmt(g.other_company)}</span> في شركات أخرى` : ""}</p></div>
					<div class="actions">${edit && cur !== "__none__" ? `<button class="btn sm" id="g-rename">تغيير الاسم</button><button class="btn sm danger" id="g-delete">حذف</button>` : ""}</div></div>
				${edit ? `<div class="toolbar"><label class="field" style="position:relative;flex:1;min-width:240px;margin:0">إضافة موظف إلى هذه المجموعة
					<input id="g-add" autocomplete="off" placeholder="ابحث بالاسم أو الرقم"><div class="suggest" id="g-add-list" hidden></div></label></div>` : ""}
				<div class="toolbar"><input type="search" id="g-q" placeholder="بحث في الأعضاء" aria-label="بحث في الأعضاء">
					<label class="check"><input type="checkbox" id="g-all" ${showAll ? "checked" : ""}> إظهار غير النشطين</label></div>
				${edit ? `<div class="bulk" id="g-bulk" hidden><b id="g-count"></b><span>نقل إلى</span>
					<select id="g-target" aria-label="المجموعة الهدف">${others.map((r) => `<option value="${esc(r.name)}">${esc(groupLabel(r.name))}</option>`).join("")}</select>
					<button class="btn sm primary" id="g-move">نقل</button></div>` : ""}
				<div class="table-wrap"><table class="t" id="g-table"><thead><tr>${edit ? `<th style="width:36px"><input type="checkbox" id="g-sel-all" aria-label="تحديد الكل"></th>` : ""}<th>الموظف</th><th>المسمى</th><th>القسم</th><th class="n">الراتب الشهري</th><th>الحالة</th></tr></thead><tbody>
				${members.map((m) => `<tr data-s="${esc((m.employee_name + " " + m.name).toLowerCase())}">${edit ? `<td><input type="checkbox" data-emp="${esc(m.name)}" aria-label="تحديد ${esc(m.employee_name)}"></td>` : ""}
					<td><a href="#/employee/${encodeURIComponent(m.name)}"><b>${esc(m.employee_name)}</b></a> <small class="num" style="color:var(--muted)">${esc(m.name)}</small></td>
					<td>${esc(m.designation || "")}</td><td>${esc(m.department || "")}</td><td class="n">${money(m.salary)}</td>
					<td>${m.status === "Active" ? pill("على رأس العمل", "green") : pill(m.status === "Left" ? "ترك العمل" : m.status, "")}</td></tr>`).join("") || `<tr><td colspan="6" class="empty">لا يوجد موظفون في هذه المجموعة</td></tr>`}
				</tbody></table></div>
			</section>
		</div>`;
		return [html, () => {
			$("#g-q").oninput = (e) => { const v = e.target.value.trim().toLowerCase(); $$("#g-table tbody tr").forEach((tr) => (tr.hidden = v && !(tr.dataset.s || "").includes(v))); };
			$("#g-all").onchange = (e) => (location.hash = link(cur, e.target.checked));
			if (!edit) return;
			const nameDialog = (title, value, label, onSave) => modal(title, `<label class="field">اسم المجموعة<input name="name" value="${esc(value)}" required maxlength="40" dir="auto"></label>
				<p class="hint">مثل الأسماء الحالية: G1559 أو M559. يظهر الاسم في دفعات الرواتب.</p>`, label, onSave);
			$("#g-new").onclick = () => nameDialog("مجموعة جديدة", "", "إنشاء", async (v) => {
				const r = await api("save_salary_group", { name: v.name }, true);
				toast(`تم إنشاء المجموعة ${r.name}. أضف إليها الموظفين`);
				location.hash = link(r.name);
			});
			const rn = $("#g-rename");
			if (rn) rn.onclick = () => nameDialog(`تغيير اسم ${cur}`, cur, "حفظ الاسم", async (v) => {
				const r = await api("save_salary_group", { name: v.name, old_name: cur }, true);
				toast("تم تغيير الاسم، وانتقل معه الموظفون ودفعات الرواتب السابقة");
				location.hash = link(r.name);
			});
			const del = $("#g-delete");
			if (del) del.onclick = async () => {
				if (!confirm(`حذف المجموعة ${cur}؟`)) return;
				try { await api("delete_salary_group", { name: cur }, true); toast("تم حذف المجموعة"); location.hash = "#/payroll/groups"; }
				catch (err) { toast(err.message, true); }
			};
			const move = async (emps, target) => {
				const r = await api("move_to_group", { employees: JSON.stringify(emps), group: target }, true);
				toast(`تم نقل ${fmt(r.moved)} موظف إلى ${groupLabel(target)}`);
				show();
			};
			bindEmpSearch($("#g-add"), $("#g-add-list"), async (p) => {
				if (!p) return;
				if (!confirm(`نقل ${p.employee_name} إلى ${groupLabel(cur)}؟`)) { $("#g-add").value = ""; return; }
				try { await move([p.name], cur); } catch (err) { toast(err.message, true); }
			});
			const boxes = () => $$("[data-emp]");
			const sync = () => {
				const n = boxes().filter((b) => b.checked).length;
				$("#g-bulk").hidden = !n;
				$("#g-count").textContent = `${fmt(n)} محدد`;
			};
			$("#g-table").addEventListener("change", (e) => { if (e.target.dataset.emp) sync(); });
			const all = $("#g-sel-all");
			if (all) all.onchange = (e) => { boxes().forEach((b) => { if (!b.closest("tr").hidden) b.checked = e.target.checked; }); sync(); };
			$("#g-move").onclick = async () => {
				const emps = boxes().filter((b) => b.checked).map((b) => b.dataset.emp);
				const target = $("#g-target").value;
				if (!emps.length || !confirm(`نقل ${emps.length} موظف إلى ${groupLabel(target)}؟`)) return;
				try { await move(emps, target); } catch (err) { toast(err.message, true); }
			};
		}];
	}

	// ------------------------------------------------------------- settings
	async function viewSettings() {
		const x = await api("get_settings");
		const dis = x.can_edit ? "" : "disabled";
		const catOf = (g) => (x.grade_categories.find((r) => r.grade === g) || {}).category || "";
		const html = `
		<div class="head"><div><h1>الإعدادات</h1><p>إعدادات محرك الرواتب. نسب التأمينات في صفحة <a href="#/gosi">التأمينات</a>.</p></div></div>
		<form class="form-main" id="set-form" style="max-width:none">
			<fieldset><legend>المحرك</legend>
				<label class="check"><input type="checkbox" name="enable_engine" ${x.enable_engine ? "checked" : ""} ${dis}> حساب الرواتب بمحرك سهل (عند الإيقاف تعود الحسابات لنظام HRMS الأساسي)</label>
			</fieldset>
			<fieldset><legend>السلف</legend>
				<label class="check"><input type="checkbox" name="postpone_advance_on_leave" ${x.postpone_advance_on_leave ? "checked" : ""} ${dis}> تأجيل قسط السلفة تلقائياً في الشهر الذي يقضي الموظف أكثر من نصفه في إجازة سنوية أو بدون راتب (يُنقل القسط إلى نهاية الخطة)</label>
			</fieldset>
			<fieldset><legend>الإجازة السنوية — المادة 109</legend>
				<label class="check"><input type="checkbox" name="leave_accrual_enabled" ${x.leave_accrual_enabled ? "checked" : ""} ${dis}> استحقاق شهري: يُضاف رصيد الشهر لكل موظف في آخر الشهر</label>
				<div class="fields" style="margin-top:12px">
					<label class="field">بداية الاستحقاق<input type="date" name="accrual_start" value="${esc(x.accrual_start || "")}" ${dis}></label>
					<label class="field">الأيام السنوية قبل الحد<input name="annual_days_short" inputmode="decimal" value="${esc(x.annual_days_short)}" ${dis}></label>
					<label class="field">الأيام السنوية بعد الحد<input name="annual_days_long" inputmode="decimal" value="${esc(x.annual_days_long)}" ${dis}></label>
					<label class="field">سنوات الخدمة للحد<input name="long_service_years" inputmode="decimal" value="${esc(x.long_service_years)}" ${dis}></label>
				</div>
				<p class="hint">رصيد الإجازة السنوية مستمر بلا حد أقصى: يتراكم شهراً بعد شهر ولا يُقسم على السنوات. التفاصيل في صفحة <a href="#/leaves/year">أرصدة الإجازات</a>.</p>
			</fieldset>
			<fieldset><legend>فئات الموظفين</legend><p class="hint">الفئة تحدد مكونات الراتب وحسابات القيد (موظفون إداريون أو عمال).</p>
				<div class="fields">${x.all_grades.map((g) => `<label class="field">${esc(g)}<select data-grade="${esc(g)}" ${dis}>
					<option value="">الافتراضي</option><option value="staff" ${catOf(g) === "staff" ? "selected" : ""}>موظف إداري</option><option value="worker" ${catOf(g) === "worker" ? "selected" : ""}>عامل</option></select></label>`).join("")}
				<label class="field">الفئة الافتراضية (بدون درجة)<select name="default_category" ${dis}><option value="staff" ${x.default_category === "staff" ? "selected" : ""}>موظف إداري</option><option value="worker" ${x.default_category === "worker" ? "selected" : ""}>عامل</option></select></label></div>
			</fieldset>
			<fieldset><legend>أيام الراتب</legend><div class="fields">
				<label class="field">خصم كل تأخير أو خروج مبكر (جزء من اليوم)<input name="late_fraction" inputmode="decimal" value="${esc(x.late_fraction)}" ${dis}></label>
			</div></fieldset>
			<fieldset><legend>الإجازة المرضية — المادة 117</legend>
				<p class="hint">أنواع الإجازات التي تُعامل كمرضية. أياً كان النوع المختار، تُحسب المرحلة من عدد الأيام في السنة المرضية.</p>
				<div class="chips">${x.all_leave_types.map((t) => `<label class="chip" style="display:inline-flex;align-items:center;gap:6px"><input type="checkbox" data-sick="${esc(t)}" ${x.sick_leave_types.includes(t) ? "checked" : ""} ${dis}>${esc(t)}</label>`).join("")}</div>
				<div class="fields">
					<label class="field">طول السنة المرضية (يوم)<input name="sick_window_days" type="number" value="${esc(x.sick_window_days)}" ${dis}></label>
					<label class="field">أيام بأجر كامل<input name="sick_full_days" type="number" value="${esc(x.sick_full_days)}" ${dis}></label>
					<label class="field">أيام بأجر جزئي<input name="sick_partial_days" type="number" value="${esc(x.sick_partial_days)}" ${dis}></label>
					<label class="field">نسبة الأجر الجزئي<input name="sick_partial_paid" inputmode="decimal" value="${esc(x.sick_partial_paid)}" ${dis}></label>
					<label class="field">أيام بدون أجر<input name="sick_unpaid_days" type="number" value="${esc(x.sick_unpaid_days)}" ${dis}></label>
				</div></fieldset>
			<fieldset><legend>التأمينات</legend><div class="fields">
				<label class="field money">الحد الأعلى لوعاء الاشتراك<input name="gosi_max_base" inputmode="decimal" value="${esc(x.gosi_max_base)}" ${dis}></label>
			</div></fieldset>
			<fieldset><legend>الخطابات</legend><div class="fields">
				<label class="field">اسم من يوقّع الخطابات<input name="letter_signer_name" value="${esc(x.letter_signer_name || "")}" ${dis}></label>
				<label class="field">صفته<input name="letter_signer_title" value="${esc(x.letter_signer_title || "")}" placeholder="مدير الموارد البشرية" ${dis}></label>
			</div><p class="hint" style="margin-top:8px">يظهران في توقيع الخطابات، ويمكن تغييرهما عند إصدار أي خطاب.</p>
			<h3 style="margin:14px 0 8px;font-size:14px">اسم الشركة كما يُكتب في الخطابات</h3>
			<div class="fields">${(x.letter_companies || []).map((c) => `<label class="field">${esc(c.company)}<input data-letter-co="${esc(c.company)}" value="${esc(c.name)}" ${dis}></label>
				<label class="field">الاسم بالإنجليزية للترجمة<input data-letter-co-en="${esc(c.company)}" dir="ltr" value="${esc(c.name_en || "")}" placeholder="يُكتب بالعربي إن تُرك فارغاً" ${dis}></label>`).join("")}</div></fieldset>
			${x.can_edit ? `<div class="form-foot"><button class="btn primary" type="submit">حفظ الإعدادات</button></div>` : `<p class="hint">التعديل لمدير الموارد البشرية فقط.</p>`}
		</form>`;
		return [html, () => {
			const form = $("#set-form");
			form.onsubmit = async (e) => {
				e.preventDefault();
				const data = Object.fromEntries(new FormData(form));
				data.enable_engine = form.enable_engine.checked ? 1 : 0;
				data.postpone_advance_on_leave = form.postpone_advance_on_leave.checked ? 1 : 0;
				data.leave_accrual_enabled = form.leave_accrual_enabled.checked ? 1 : 0;
				if (!data.enable_engine && !confirm("إيقاف المحرك يعيد حساب الرواتب الجديدة بطريقة HRMS الأساسية (بدون تصحيح التأمينات والإجازة المرضية). متأكد؟")) return;
				data.grade_categories = $$("[data-grade]").filter((el) => el.value).map((el) => ({ grade: el.dataset.grade, category: el.value }));
				data.sick_leave_types = $$("[data-sick]").filter((el) => el.checked).map((el) => el.dataset.sick);
				data.letter_companies = Object.fromEntries($$("[data-letter-co]").map((el) => [el.dataset.letterCo, el.value]));
				data.letter_companies_en = Object.fromEntries($$("[data-letter-co-en]").map((el) => [el.dataset.letterCoEn, el.value]));
				try { await api("save_settings", { data: JSON.stringify(data) }, true); toast("تم حفظ الإعدادات"); show(); }
				catch (err) { toast(err.message, true); }
			};
		}];
	}

	// ------------------------------------------------------- leave year
	async function viewLeaveYear(params) {
		const year = params.get("year") || "";
		const x = await api("leave_year", { year, company: S.company });
		const r = x.rules, job = x.job;
		const empLink = (e) => `<a href="#/employee/${encodeURIComponent(e.employee)}?tab=leaves"><b>${esc(e.employee_name)}</b></a> <small class="num" style="color:var(--muted)">${esc(e.employee)}</small>`;
		const list = (title, sub, rows, cols, cell) => rows.length ? `<details class="card" style="padding:18px 22px"><summary style="cursor:pointer"><b>${title} (${fmt(rows.length)})</b> <span class="hint">${sub}</span></summary>
			<div class="table-wrap" style="margin-top:12px"><table class="t"><thead><tr>${cols.map((c) => `<th>${c}</th>`).join("")}</tr></thead><tbody>${rows.map((e) => `<tr>${cell(e)}</tr>`).join("")}</tbody></table></div></details>` : "";
		const jobBox = !job ? "" : job.state === "running" ? `<div class="alert medium" style="margin-top:14px"><span class="dot"></span><div><div class="t">جارٍ فتح السنة… <span class="num" id="ly-time">${fmt(Math.floor((job.seconds || 0) / 60))}</span> دقيقة</div><div class="s">يستغرق عادةً من 3 إلى 10 دقائق. يمكنك مغادرة الصفحة، وستتحدث وحدها عند الانتهاء.</div></div></div>`
			: job.state === "failed" ? `<div class="err-box" style="margin-top:14px">تعذّر فتح السنة: ${esc(job.error)}</div>`
			: `<div class="ok-box">تم فتح السنة: <b class="num">${fmt(job.annual)}</b> رصيداً سنوياً بترحيل المتبقي، و<b class="num">${fmt(job.fixed)}</b> رصيداً للإجازات الأخرى (زواج، وفاة، مرضية…). ${job.nothing_to_carry ? `<span class="num">${fmt(job.nothing_to_carry)}</span> موظفاً بلا رصيد مُرحَّل يبدأ رصيدهم مع أول استحقاق شهري.` : ""}${job.errors && job.errors.length ? `<br>تعذّر لـ <b class="num">${fmt(job.errors.length)}</b>: ${job.errors.map((e) => `${esc(e.employee_name)} — ${esc(e.error)}`).join("؛ ")}` : ""}</div>`;
		const html = `
		<div class="head"><div><h1>أرصدة الإجازات ${esc(x.year)}</h1><p>استحقاق شهري حسب المادة 109: <b class="num">${fmt(r.short / 12)}</b> يوم شهرياً (${fmt(r.short)} سنوياً)، و<b class="num">${fmt(r.long / 12)}</b> يوم شهرياً (${fmt(r.long)} سنوياً) بعد ${fmt(r.years)} سنوات خدمة أو لمن سياسته ${fmt(r.long)} يوماً.</p></div>
			<div class="actions"><a class="btn" href="#/leaves/year?year=${Number(x.year) - 1}">${Number(x.year) - 1}</a><a class="btn" href="#/leaves/year?year=${Number(x.year) + 1}">${Number(x.year) + 1}</a></div></div>
		<div class="grid kpi">
			<div class="card"><div class="hint">موظفون على رأس العمل</div><b class="num" style="font-size:26px">${fmt(x.employees)}</b></div>
			<div class="card"><div class="hint">رصيد مُرحَّل من السنة السابقة</div><b class="num" style="font-size:26px">${fmt(x.carry_total)}</b><div class="hint">يوماً لـ ${fmt(x.with_carry)} موظفاً</div></div>
			<div class="card"><div class="hint">يستحقون ${fmt(r.long / 12)} شهرياً</div><b class="num" style="font-size:26px">${fmt(x.long)}</b></div>
			<div class="card"><div class="hint">يستحقون ${fmt(r.short / 12)} شهرياً</div><b class="num" style="font-size:26px">${fmt(x.short)}</b></div>
		</div>
		<section class="card"><h2>فتح السنة</h2>
			<p class="sub"><b>الإجازة السنوية رصيد مستمر:</b> لكل موظف رصيد واحد بلا حد أقصى، يُرحَّل إليه المتبقي من الرصيد السابق مرة واحدة، ثم يُضاف إليه الاستحقاق الشهري في آخر كل شهر. لا يُقسم على السنوات، فالإجازة الممتدة بين سنتين تُسجّل طلباً واحداً، ولا يلزم فتحه مرة أخرى.
			فتح السنة يجدد أيضاً أرصدة الإجازات الأخرى (زواج، وفاة، مرضية، حج…) بنفس أيام السنة السابقة. الإجازات التي تُعتمد أو تُلغى لاحقاً في الفترة السابقة تُعدّل الرصيد المُرحَّل تلقائياً.</p>
			<div class="kv" style="margin-top:8px"><span>مفتوحة حالياً</span><span><b class="num">${fmt(x.opened)}</b> من ${fmt(x.employees)}</span><span>الاستحقاق الشهري</span><span>${r.enabled ? `مفعّل من <span class="num">${esc(r.start)}</span>` : "موقوف (من الإعدادات)"}</span></div>
			${x.can_edit ? `<div class="form-foot" style="margin-top:14px"><button class="btn primary" id="ly-open" ${job && job.state === "running" ? "disabled" : ""}>${x.opened ? "إكمال فتح السنة للباقين" : `فتح سنة ${esc(x.year)}`}</button></div>` : `<p class="hint">فتح السنة لمدير الموارد البشرية فقط.</p>`}
			${jobBox}
		</section>
		${list("تكتمل لهم 5 سنوات خلال السنة ونوع إجازتهم 21 يوماً", `يُحسب لهم ${fmt(r.long / 12)} شهرياً تلقائياً من الشهر الذي يكملون فيه ${fmt(r.years)} سنوات`, x.reaches_long, ["الموظف", "نوع الإجازة", "سنوات الخدمة في 1 يناير"], (e) => `<td>${empLink(e)}</td><td>${esc(e.leave_type)}</td><td class="num">${fmt(e.years)}</td>`)}
		${list("لهم تخصيص سارٍ يمتد إلى السنة", "يبدأ رصيدهم الجديد في اليوم التالي لانتهائه مع ترحيل المتبقي", x.covered, ["الموظف", "نوع الإجازة", "ينتهي التخصيص الحالي"], (e) => `<td>${empLink(e)}</td><td>${esc(e.leave_type)}</td><td class="num">${esc(e.covered_to)}</td>`)}
		${list("بلا أي رصيد سنوي سابق", "يبدأ رصيدهم من الاستحقاق الشهري. إن كان لهم رصيد قديم غير مسجّل أضفه يدوياً", x.no_history, ["الموظف", "النوع المختار", "الاستحقاق الشهري", "سنوات الخدمة"], (e) => `<td>${empLink(e)}</td><td>${esc(e.leave_type)}</td><td class="num">${fmt(e.monthly)}</td><td class="num">${fmt(e.years)}</td>`)}
		${list("أعلى الأرصدة المُرحَّلة", "", x.top_carry, ["الموظف", "نوع الإجازة", "المُرحَّل"], (e) => `<td>${empLink(e)}</td><td>${esc(e.leave_type)}</td><td class="num"><b>${fmt(e.carry)}</b></td>`)}`;
		return [html, () => {
			const btn = $("#ly-open");
			if (btn) btn.onclick = async () => {
				if (!confirm(`فتح أرصدة ${x.year} لـ ${fmt(x.employees - x.opened)} موظفاً مع ترحيل المتبقي؟`)) return;
				btn.disabled = true;
				try { await api("open_leave_year", { year: x.year, company: S.company }, true); show(); }
				catch (err) { btn.disabled = false; toast(err.message, true); }
			};
			if (job && job.state === "running") {
				const here = location.hash;
				const poll = async () => {
					if (location.hash !== here) return;
					try {
						const j = await api("leave_year_job", { year: x.year, company: S.company });
						if (!j || j.state !== "running") return show();
						const t = $("#ly-time");
						if (t) t.textContent = fmt(Math.floor((j.seconds || 0) / 60));
					} catch (e) { /* try again on the next tick */ }
					setTimeout(poll, 10000);
				};
				setTimeout(poll, 10000);
			}
		}];
	}

	// ------------------------------------------------------------ reports
	const REPORTS = [
		["reports/employee", "كشف موظف", "الراتب وتعديلاته، القسائم، السلف، الإجازات والأرصدة، والحضور لموظف واحد خلال فترة."],
		["reports/financial", "كشف حساب مالي", "حساب الموظف في الحسابات: الرواتب والعهد والسلف والبدلات وكل حركة مالية عليه، برصيد متحرك."],
		["eos", "نهاية الخدمة والمخالصة", "مكافأة نهاية الخدمة حسب نظام العمل مع المخالصة النهائية: رصيد الإجازات، الأيام الأخيرة، العهد والسلف وكل رصيد على حساب الموظف."],
		["reports/attendance", "تقرير الحضور الشهري", "لكل موظف في الشهر: الحضور، أيام ودقائق التأخير والخروج المبكر، الغياب، الإجازات، الأيام غير المسجّلة وخصم التأخير، مع كشف يومي لكل موظف."],
		["reports/leaves", "كشف الإجازات", "إجازات الموظفين خلال فترة مع ملخص حسب النوع وأرصدة الإجازة السنوية."],
	];

	function viewReports() {
		return `<div class="head"><div><h1>التقارير</h1><p>كل تقرير يُطبع أو يُحفظ PDF ويُصدَّر إلى Excel</p></div></div>
		<div class="grid two">${REPORTS.filter(([id]) => opens(id)).map(([id, title, desc]) => `
			<a class="card report-card" href="#/${id}"><h2>${title}</h2><p class="hint">${desc}</p></a>`).join("")}</div>`;
	}

	const YEAR = () => S.boot.today.slice(0, 4);
	const reportQuery = (o) => { const q = new URLSearchParams(); Object.entries(o).forEach(([k, v]) => { if (v) q.set(k, v); }); return q.toString(); };
	const xlsxUrl = (kind, args) => `/api/method/sahl_hr.api.report_xlsx?${new URLSearchParams({ kind, args: JSON.stringify(args) })}`;

	function cell(v, kind) {
		if (v == null || v === "") return "";
		if (kind === "money") return `<span class="num">${Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>`;
		if (kind === "num") return `<span class="num">${fmt(v)}</span>`;
		if (kind === "date") return `<span class="num">${esc(v)}</span>`;
		if (kind === "month") return esc(AR_MONTH.format(d(v + "-01")));
		if (kind === "bal") return `<span class="num">${Number(Math.abs(v)).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>${Math.abs(v) >= 0.005 ? ` <small class="bal ${v > 0 ? "on" : "for"}">${v > 0 ? "عليه" : "له"}</small>` : ""}`;
		if (kind === "emp") return `<a class="num" href="#/employee/${encodeURIComponent(v)}">${esc(v)}</a>`;
		return esc(v);
	}
	const isN = (k) => k === "money" || k === "num" || k === "bal";
	const dates = (t) => esc(t).replace(/\d{4}-\d{2}-\d{2}/g, (m) => `<span class="num dt">${m}</span>`);

	// One report: the same structure the server exports to Excel.
	function reportBody(r) {
		const p = r.print || {};
		const tbl = (t) => `<section class="rp-sec">
			<h2>${dates(t.title)} <small class="num">${t.rows.length ? fmt(t.rows.length) : ""}</small></h2>
			${t.rows.length ? `<div class="rp-scroll"><table class="t rp-t"><thead><tr>${t.columns.map((c) => `<th class="${isN(c.kind) ? "n" : ""}">${esc(c.label)}</th>`).join("")}</tr></thead>
			<tbody>${t.rows.map((row) => `<tr>${row.map((v, i) => `<td class="${isN(t.columns[i].kind) ? "n" : ""}">${t.drill && i === t.link ? `<a class="num" href="#/${esc(t.drill)}${encodeURIComponent(v)}">${esc(v)}</a>` : cell(v, t.columns[i].kind)}</td>`).join("")}</tr>`).join("")}</tbody>
			${t.total ? `<tfoot><tr>${t.total.map((v, i) => `<td class="${isN(t.columns[i].kind) ? "n" : ""}">${i === 0 ? esc(v) : cell(v, t.columns[i].kind)}</td>`).join("")}</tr></tfoot>` : ""}
			</table></div>` : `<p class="empty">لا يوجد خلال الفترة</p>`}
			${t.note ? `<p class="hint">${esc(t.note)}</p>` : ""}</section>`;
		return `<article class="report${r.wide ? " wide" : ""}${r.compact ? " compact" : ""}">
			<header class="rp-head">
				<div><div class="sp-co">${esc(p.company || "")}</div>${p.tax_id ? `<div class="sp-muted">الرقم الضريبي <span class="num">${esc(p.tax_id)}</span></div>` : ""}
					<h1>${esc(r.title)}</h1><div class="sp-muted">${dates(r.subtitle)}</div></div>
				${p.logo ? `<img src="${esc(p.logo)}" alt="">` : ""}
			</header>
			${r.info.length ? `<div class="sp-info rp-info">${r.info.map(([k, v]) => `<div><span>${esc(k)}</span><b>${esc(v || "—")}</b></div>`).join("")}</div>` : ""}
			${r.cards.length ? `<div class="sum rp-cards">${r.cards.map(([k, v, kind]) => `<div><b>${cell(v, kind) || "0"}</b><span>${esc(k)}</span></div>`).join("")}</div>` : ""}
			${r.tables.map(tbl).join("")}
			${r.sign ? `<div class="sp-sign rp-sign"><div>الموارد البشرية</div><div>الإدارة المالية</div><div>المدير العام</div></div>
				<p class="rp-ack">أقر أنا الموقع أدناه باستلام كامل مستحقاتي المذكورة أعلاه، وأنه لا يوجد لي أي حقوق أخرى لدى الشركة.<br>الاسم: ${esc(r.employee_name)} &nbsp; التوقيع: ................ &nbsp; التاريخ: ................</p>` : ""}
			<footer class="sp-foot rp-foot"><span>${esc(r.title)}</span><span>طُبع بواسطة ${esc(p.printed_by || "")} في <span class="num">${esc(p.printed_on || "")}</span></span></footer>
		</article>`;
	}

	const reportActions = (kind, args) => `<div class="actions">
		<button class="btn" type="button" data-print>طباعة / PDF</button>
		<a class="btn primary" href="${esc(xlsxUrl(kind, args))}" download>تصدير Excel</a></div>`;

	const periodFields = (from, to) => `
		<label class="field">من<input type="date" name="from_date" value="${esc(from || "")}"></label>
		<label class="field">إلى<input type="date" name="to_date" value="${esc(to || "")}"></label>`;
	const periodChips = (joining) => `<div class="chips">
		<button type="button" class="btn sm" data-from="${YEAR()}-01-01" data-to="${S.boot.today}">هذه السنة</button>
		<button type="button" class="btn sm" data-from="${YEAR() - 1}-01-01" data-to="${YEAR() - 1}-12-31">السنة الماضية</button>
		${joining ? `<button type="button" class="btn sm" data-from="${esc(joining)}" data-to="${S.boot.today}">منذ المباشرة</button>` : ""}</div>`;
	function bindChips(form, go) {
		$$("[data-from]", form).forEach((b) => (b.onclick = () => { form.from_date.value = b.dataset.from; form.to_date.value = b.dataset.to; go(); }));
	}

	async function viewReportEmployee(params) {
		const emp = params.get("employee") || "";
		const from = params.get("from_date") || `${YEAR()}-01-01`, to = params.get("to_date") || S.boot.today;
		const r = emp ? await api("report_employee", { employee: emp, from_date: from, to_date: to }) : null;
		const html = `
		<div class="head no-print"><div><h1>كشف موظف</h1><p>${r ? `<a href="#/employee/${encodeURIComponent(emp)}">${esc(r.employee_name)}</a> · ${dates(r.subtitle)}` : "اختر الموظف والفترة"}</p></div>
			${r ? reportActions("statement", { employee: emp, from_date: r.from_date, to_date: r.to_date }) : ""}</div>
		<form class="card rp-filters no-print" id="rf" novalidate>
			<div class="fields">
				<label class="field" style="position:relative">الموظف<input id="emp" autocomplete="off" value="${esc(r ? r.employee_name : "")}" placeholder="ابحث بالاسم أو الرقم"><div class="suggest" id="emp-list" hidden></div></label>
				${periodFields(r ? r.from_date : from, r ? r.to_date : to)}
			</div>
			<div class="rp-bar">${periodChips(r && r.joining)}<button class="btn primary" type="submit">عرض الكشف</button></div>
		</form>
		${r ? reportBody(r) : ""}`;
		return [html, () => {
			const form = $("#rf");
			let picked = emp;
			bindEmpSearch($("#emp"), $("#emp-list"), (x) => { picked = x ? x.name : ""; if (x) go(); });
			const go = () => {
				if (!picked) { toast("اختر الموظف", true); return; }
				location.hash = "#/reports/employee?" + reportQuery({ employee: picked, from_date: form.from_date.value, to_date: form.to_date.value });
			};
			bindChips(form, go);
			form.onsubmit = (ev) => { ev.preventDefault(); go(); };
		}];
	}

	async function viewReportLeaves(params) {
		const f = {
			from_date: params.get("from_date") || `${YEAR()}-01-01`, to_date: params.get("to_date") || S.boot.today,
			leave_type: params.get("leave_type") || "", status: params.get("status") || "", department: params.get("department") || "",
		};
		const [o, r] = await Promise.all([
			api("report_leaves_options", { company: S.company }),
			api("report_leaves", { company: S.company, ...f }),
		]);
		const opt = (list, cur, all) => `<option value="">${all}</option>` + list.map((x) => {
			const [v, l] = typeof x === "string" ? [x, x.replace(/ - [^-]+$/, "")] : [x.value, x.label];
			return `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(l)}</option>`;
		}).join("");
		const html = `
		<div class="head no-print"><div><h1>كشف الإجازات</h1><p>${dates(r.subtitle)}</p></div>
			${reportActions("leaves", { company: S.company, ...f })}</div>
		<form class="card rp-filters no-print" id="rf" novalidate>
			<div class="fields">
				${periodFields(f.from_date, f.to_date)}
				<label class="field">نوع الإجازة<select name="leave_type">${opt(o.leave_types, f.leave_type, "كل الأنواع")}</select></label>
				<label class="field">الحالة<select name="status">${opt(o.statuses, f.status, "كل الحالات")}</select></label>
				<label class="field">القسم<select name="department">${opt(o.departments, f.department, "كل الأقسام")}</select></label>
			</div>
			<div class="rp-bar">${periodChips()}<button class="btn primary" type="submit">عرض الكشف</button></div>
		</form>
		${reportBody(r)}`;
		return [html, () => {
			const form = $("#rf");
			const go = () => { location.hash = "#/reports/leaves?" + reportQuery(Object.fromEntries(new FormData(form))); };
			bindChips(form, go);
			form.onchange = (ev) => { if (ev.target.tagName === "SELECT") go(); };
			form.onsubmit = (ev) => { ev.preventDefault(); go(); };
		}];
	}


	async function viewReportFinancial(params) {
		const emp = params.get("employee") || "", kind = params.get("kind") || "";
		const from = params.get("from_date") || `${YEAR()}-01-01`, to = params.get("to_date") || S.boot.today;
		const [kinds, r] = await Promise.all([
			api("report_financial_options"),
			emp ? api("report_financial", { employee: emp, from_date: from, to_date: to, kind }) : null,
		]);
		const html = `
		<div class="head no-print"><div><h1>كشف حساب مالي</h1><p>${r ? `<a href="#/employee/${encodeURIComponent(emp)}">${esc(r.employee_name)}</a> · ${dates(r.subtitle)}` : "اختر الموظف والفترة"}</p></div>
			${r ? reportActions("financial", { employee: emp, from_date: r.from_date, to_date: r.to_date, kind }) : ""}</div>
		<form class="card rp-filters no-print" id="rf" novalidate>
			<div class="fields">
				<label class="field" style="position:relative">الموظف<input id="emp" autocomplete="off" value="${esc(r ? r.employee_name : "")}" placeholder="ابحث بالاسم أو الرقم"><div class="suggest" id="emp-list" hidden></div></label>
				${periodFields(r ? r.from_date : from, r ? r.to_date : to)}
				<label class="field">البند<select name="kind"><option value="">كل البنود</option>${kinds.map((k) => `<option value="${esc(k.value)}" ${k.value === kind ? "selected" : ""}>${esc(k.label)}</option>`).join("")}</select></label>
			</div>
			<div class="rp-bar">${periodChips(r && r.joining)}<button class="btn primary" type="submit">عرض الكشف</button></div>
		</form>
		${r ? reportBody(r) : ""}`;
		return [html, () => {
			const form = $("#rf");
			let picked = emp;
			const go = () => {
				if (!picked) { toast("اختر الموظف", true); return; }
				location.hash = "#/reports/financial?" + reportQuery({ employee: picked, from_date: form.from_date.value, to_date: form.to_date.value, kind: form.kind.value });
			};
			bindEmpSearch($("#emp"), $("#emp-list"), (x) => { picked = x ? x.name : ""; if (x) go(); });
			bindChips(form, go);
			form.kind.onchange = go;
			form.onsubmit = (ev) => { ev.preventDefault(); go(); };
		}];
	}


	// ------------------------------------------------------------ end of service
	const EOS_STATUS = { Draft: ["مسودة", ""], Approved: ["معتمدة", "green"], Cancelled: ["ملغاة", "red"] };
	const eosPill = (st) => pill((EOS_STATUS[st] || [st])[0], (EOS_STATUS[st] || [, ""])[1]);

	async function viewEosList(params) {
		const year = params.get("year") || YEAR(), tab = params.get("tab") || "pending";
		const x = await api("end_of_service_overview", { company: S.company, year });
		const t = x.totals;
		const link = (o) => "#/eos?" + new URLSearchParams({ year, tab, ...o });
		const pend = x.pending.map((r) => `<tr>
			<td><a href="#/employee/${encodeURIComponent(r.name)}"><b>${esc(r.employee_name)}</b></a> <small class="num" style="color:var(--muted)">${esc(r.name)}</small></td>
			<td>${esc(r.department)}</td><td><span class="num">${esc(r.date_of_joining || "")}</span></td>
			<td>${r.relieving_date ? `<span class="num">${esc(r.relieving_date)}</span>` : "—"}</td>
			<td>${r.kind === "left" ? pill("ترك العمل", "red") : r.resignation_letter_date ? pill("قدّم استقالة", "violet") : pill("آخر يوم محدد", "violet")}</td>
			<td><a class="btn sm primary" href="#/eos/calc?employee=${encodeURIComponent(r.name)}">احسب المخالصة</a></td></tr>`).join("");
		const saved = x.saved.map((r) => `<tr>
			<td><a href="#/eos/calc?id=${encodeURIComponent(r.name)}" class="num">${esc(r.name)}</a></td>
			<td><a href="#/employee/${encodeURIComponent(r.employee)}"><b>${esc(r.employee_name)}</b></a></td>
			<td><span class="num">${esc(r.end_date)}</span></td><td>${esc(r.reason_label || "")}</td>
			<td class="n">${fmt(r.service_years, 2)}</td><td class="n">${money(r.award)}</td><td class="n"><b>${money(r.net)}</b></td>
			<td>${eosPill(r.status)}</td></tr>`).join("");
		return `
		<div class="head"><div><h1>نهاية الخدمة</h1><p>المخالصات النهائية ومكافآت نهاية الخدمة في مكان واحد</p></div>
			<div class="actions"><a class="btn" href="${link({ year: Number(year) - 1 })}">${Number(year) - 1}</a><a class="btn" href="${link({ year: Number(year) + 1 })}">${Number(year) + 1}</a>
			<a class="btn primary" href="#/eos/calc">+ مخالصة جديدة</a></div></div>
		<div class="sum" style="margin:16px 0">
			<div><b class="num">${fmt(t.pending)}</b><span>بحاجة إلى مخالصة</span></div>
			<div><b class="num">${fmt(t.drafts)}</b><span>مسودات</span></div>
			<div><b class="num">${fmt(t.approved)}</b><span>معتمدة في ${esc(year)}</span></div>
			<div><b class="num">${fmt(t.award)}</b><span>مكافآت نهاية الخدمة المعتمدة</span></div>
			<div><b class="num">${fmt(t.net)}</b><span>صافي المخالصات المعتمدة</span></div>
		</div>
		<nav class="tabs" aria-label="نهاية الخدمة">
			<a href="${link({ tab: "pending" })}" ${tab === "pending" ? 'aria-current="page"' : ""}>بحاجة إلى مخالصة <span class="count">${fmt(t.pending)}</span></a>
			<a href="${link({ tab: "saved" })}" ${tab === "saved" ? 'aria-current="page"' : ""}>المخالصات <span class="count">${fmt(x.saved.length)}</span></a></nav>
		<section class="card">${tab === "pending" ? `
			<p class="hint" style="margin-bottom:10px">من ترك العمل في ${esc(year)}، ومن له آخر يوم عمل أو استقالة مسجّلة، ولم تُعمل له مخالصة بعد.</p>
			<div class="table-wrap"><table class="t"><thead><tr><th>الموظف</th><th>القسم</th><th>المباشرة</th><th>آخر يوم عمل</th><th>الحالة</th><th></th></tr></thead>
			<tbody>${pend || `<tr><td colspan="6" class="empty">لا يوجد</td></tr>`}</tbody></table></div>` : `
			<div class="table-wrap"><table class="t"><thead><tr><th>الرقم</th><th>الموظف</th><th>نهاية الخدمة</th><th>السبب</th><th class="n">السنوات</th><th class="n">المكافأة</th><th class="n">الصافي</th><th>الحالة</th></tr></thead>
			<tbody>${saved || `<tr><td colspan="8" class="empty">لا توجد مخالصات بتاريخ نهاية خدمة في ${esc(year)}</td></tr>`}</tbody></table></div>`}</section>`;
	}

	async function viewEos(params) {
		const id = params.get("id") || "";
		const q = {};
		["end_date", "reason", "contract", "wage", "leave_days", "unpaid_days", "exclude_lwp", "extra"].forEach((k) => { if (params.get(k) != null) q[k] = params.get(k); });
		let emp = params.get("employee") || "";
		const [o, r] = await Promise.all([
			api("end_of_service_options"),
			id ? api("end_of_service", { id }) : emp ? api("end_of_service", { employee: emp, ...q }) : null,
		]);
		if (r) emp = r.employee;
		const doc = r && r.doc, locked = doc && doc.status !== "Draft";
		const inp = r ? r.inputs : {};
		const extra = inp.extra || [];
		const ex = r && !doc && r.existing;
		const html = `
		<div class="head no-print"><div><h1>${doc ? `مخالصة <span class="num">${esc(doc.name)}</span> ${eosPill(doc.status)}` : "مخالصة نهائية ومكافأة نهاية الخدمة"}</h1>
			<p><a href="#/eos">نهاية الخدمة</a>${r ? ` · <a href="#/employee/${encodeURIComponent(emp)}">${esc(r.employee_name)}</a> · ${dates(r.subtitle)}` : ""}
			${doc && doc.approved_by ? ` · اعتمدها ${esc(doc.approved_by)} في <span class="num">${esc(doc.approved_on)}</span>` : ""}</p></div>
			${r ? `<div class="actions">
				${doc && doc.status === "Draft" && A("manager") ? `<button class="btn primary" type="button" id="eos-approve">اعتماد</button>` : ""}
				${doc && doc.status === "Draft" ? `<button class="btn danger" type="button" id="eos-cancel">حذف المسودة</button>` : ""}
				${doc && doc.status === "Approved" && A("manager") ? `<button class="btn danger" type="button" id="eos-cancel">إلغاء الاعتماد</button>` : ""}
				<button class="btn" type="button" data-print>طباعة / PDF</button>
				<a class="btn" href="${esc(xlsxUrl("eos", id ? { id } : { employee: emp, ...q }))}" download>Excel</a></div>` : ""}</div>
		${ex ? `<div class="card err-box no-print" style="margin-top:12px">لهذا الموظف مخالصة ${ex.status === "Approved" ? "معتمدة" : "محفوظة كمسودة"}: <a href="#/eos/calc?id=${encodeURIComponent(ex.name)}" class="num">${esc(ex.name)}</a>${ex.status === "Draft" ? ". الحفظ من هنا يحدّثها." : "."}</div>` : ""}
		${locked ? `<p class="hint no-print" style="margin:12px 0">${doc.status === "Approved" ? "المخالصة معتمدة: أرقامها محفوظة كما كانت عند الاعتماد ولا تتغير بتغيّر الحسابات لاحقاً." : "المخالصة ملغاة."}</p>` : `
		<form class="card rp-filters no-print" id="rf" novalidate>
			<div class="fields">
				<label class="field" style="position:relative">الموظف<input id="emp" autocomplete="off" value="${esc(r ? r.employee_name : "")}" placeholder="ابحث بالاسم أو الرقم" ${doc ? "disabled" : ""}><div class="suggest" id="emp-list" hidden></div></label>
				<label class="field">تاريخ نهاية الخدمة (آخر يوم عمل)<input type="date" name="end_date" value="${esc(inp.end_date || "")}"></label>
				<label class="field">نوع العقد<select name="contract">${o.contracts.map((c) => `<option value="${esc(c.value)}" ${c.value === inp.contract ? "selected" : ""}>${esc(c.label)}</option>`).join("")}</select></label>
				<label class="field">سبب انتهاء العلاقة<select name="reason"></select></label>
				<label class="field money">الأجر الشهري الأخير<input name="wage" inputmode="decimal" value="${esc(inp.wage ?? "")}"></label>
				<label class="field">أيام رصيد الإجازات<input name="leave_days" inputmode="decimal" value="${esc(inp.leave_days ?? "")}"></label>
				<label class="field">أيام مستحقة بعد آخر قسيمة<input name="unpaid_days" inputmode="decimal" value="${esc(inp.unpaid_days ?? "")}"></label>
			</div>
			${r ? `<p class="hint" style="margin-top:8px">القيم المحسوبة من النظام: الأجر <span class="num">${fmt(inp.computed_wage)}</span> · رصيد الإجازات <span class="num">${fmt(inp.computed_leave)}</span> يوم · الأيام الأخيرة <span class="num">${fmt(inp.computed_unpaid)}</span>. عدّلها إن لزم.</p>` : ""}
			<label class="check" style="margin-top:10px"><input type="checkbox" name="exclude_lwp" ${!r || inp.exclude_lwp ? "checked" : ""}> استبعاد ما زاد على 20 يوماً من الإجازات بدون أجر من مدة الخدمة (المادة 116)${inp.lwp_excess ? ` — <span class="num">${fmt(inp.lwp_excess)}</span> يوم` : ""}</label>
			<h3 style="margin:16px 0 8px;font-size:14px">بنود إضافية <span class="hint">(تذكرة، غرامة، تعويض…)</span></h3>
			<div id="extra"></div>
			<div class="rp-bar"><button class="btn sm" type="button" id="add-extra">+ بند</button>
				<div class="chips"><button class="btn" type="submit" data-act="calc">احسب</button>${r ? `<button class="btn primary" type="submit" data-act="save">${doc ? "حفظ التعديلات" : "حفظ المخالصة"}</button>` : ""}</div></div>
		</form>`}
		${r ? reportBody(r).replace('<article class="report', '<article class="no-print report') + eosPrint(r) : ""}`;
		return [html, () => {
			const act = (sel, fn) => { const b = $(sel); if (b) b.onclick = fn; };
			act("#eos-approve", async () => {
				if (!confirm("اعتماد المخالصة؟ تُحفظ أرقامها كما هي ولا تتغير بعد ذلك.")) return;
				try { await api("end_of_service_approve", { id: doc.name }, true); toast("تم اعتماد المخالصة"); show(); } catch (e) { toast(e.message, true); }
			});
			act("#eos-cancel", async () => {
				if (!confirm(doc.status === "Draft" ? "حذف المسودة؟" : "إلغاء اعتماد المخالصة؟ تبقى محفوظة بحالة «ملغاة».")) return;
				try { await api("end_of_service_cancel", { id: doc.name }, true); toast("تم"); location.hash = "#/eos?tab=saved"; } catch (e) { toast(e.message, true); }
			});
			const form = $("#rf");
			if (!form) return;
			let picked = emp;
			const lines = extra.map((x) => ({ ...x }));
			const paintReasons = () => {
				const c = form.contract.value, cur = form.reason.value || inp.reason;
				form.reason.innerHTML = o.reasons.filter((x) => x.contracts.includes(c)).map((x) => `<option value="${esc(x.value)}" ${x.value === cur ? "selected" : ""}>${esc(x.label)} (${esc(x.basis)})</option>`).join("");
			};
			const paintExtra = () => {
				$("#extra").innerHTML = lines.map((x, i) => `<div class="toolbar" style="margin-bottom:8px">
					<input data-i="${i}" data-k="label" value="${esc(x.label || "")}" placeholder="البند" style="flex:2">
					<input data-i="${i}" data-k="amount" value="${esc(x.amount || "")}" inputmode="decimal" placeholder="المبلغ" style="flex:1">
					<select data-i="${i}" data-k="type"><option value="add" ${x.type !== "deduct" ? "selected" : ""}>للموظف</option><option value="deduct" ${x.type === "deduct" ? "selected" : ""}>على الموظف</option></select>
					<button class="btn sm danger" type="button" data-rm="${i}">حذف</button></div>`).join("");
			};
			$("#extra").addEventListener("input", (e) => { const t = e.target; if (t.dataset.i != null) lines[t.dataset.i][t.dataset.k] = t.value; });
			$("#extra").addEventListener("click", (e) => { const b = e.target.closest("[data-rm]"); if (b) { lines.splice(Number(b.dataset.rm), 1); paintExtra(); } });
			$("#add-extra").onclick = () => { lines.push({ label: "", amount: "", type: "add" }); paintExtra(); };
			form.contract.onchange = paintReasons;
			paintReasons(); paintExtra();
			const values = () => {
				const keep = lines.filter((x) => (x.label || "").trim() && num(x.amount)).map((x) => ({ ...x, amount: num(x.amount) }));
				const n = (v) => (v === "" ? "" : num(v));
				return { end_date: form.end_date.value, contract: form.contract.value, reason: form.reason.value, wage: n(form.wage.value),
					leave_days: n(form.leave_days.value), unpaid_days: n(form.unpaid_days.value), exclude_lwp: form.exclude_lwp.checked ? 1 : 0, extra: keep };
			};
			const go = (reset) => {
				if (!picked) { toast("اختر الموظف", true); return; }
				const v = reset ? {} : values();
				const qs = Object.entries({ ...(id ? { id } : { employee: picked }), ...v, extra: v.extra && v.extra.length ? JSON.stringify(v.extra) : "" })
					.filter(([, x]) => x !== "" && x != null);
				if (id && !reset) { save(v); return; }
				location.hash = "#/eos/calc?" + new URLSearchParams(qs).toString();
			};
			const save = async (v) => {
				try {
					const name = await api("end_of_service_save", { employee: picked, id, inputs: JSON.stringify(v) }, true);
					toast("تم حفظ المخالصة كمسودة");
					if (location.hash === `#/eos/calc?id=${encodeURIComponent(name)}`) show(); else location.hash = `#/eos/calc?id=${encodeURIComponent(name)}`;
				} catch (e) { toast(e.message, true); }
			};
			bindEmpSearch($("#emp"), $("#emp-list"), (x) => { picked = x ? x.name : ""; if (x) go(true); });
			form.end_date.onchange = () => { form.leave_days.value = ""; form.unpaid_days.value = ""; };
			form.onsubmit = (ev) => {
				ev.preventDefault();
				if (ev.submitter && ev.submitter.dataset.act === "save") { if (!picked) { toast("اختر الموظف", true); return; } save(values()); } else go(false);
			};
		}];
	}

	// Printed settlement: one A4 page.
	function eosPrint(r) {
		const c = r.calc, p = r.print || {}, doc = r.doc;
		const m = (v) => (v == null || v === "" ? "" : `<span class="num">${Number(v).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}</span>`);
		const [y, mo, dd] = c.duration;
		const info = [
			["اسم الموظف", esc(r.employee_name)], ["الرقم الوظيفي", `<span class="num">${esc(r.employee)}</span>`], ["رقم الهوية / الإقامة", `<span class="num">${esc(c.id_number || "—")}</span>`],
			["الجنسية", esc(c.nationality || "—")], ["المسمى الوظيفي", esc(c.designation || "—")], ["القسم", esc(c.department || "—")],
			["تاريخ المباشرة", `<span class="num">${esc(c.start)}</span>`], ["آخر يوم عمل", `<span class="num">${esc(c.end)}</span>`], ["نوع العقد", esc(c.contract_label)],
		];
		const parts = Object.entries(c.parts || {}).filter(([, v]) => v).map(([k, v]) => `${esc(k)} ${m(v)}`).join(" + ");
		const calcRows = [
			["مدة الخدمة", `${y} سنة، ${mo} شهر، ${dd} يوم${c.excluded ? ` <small>(بعد استبعاد ${fmt(c.excluded)} يوم)</small>` : ""}`],
			["الأجر الشهري الأخير", `${m(c.wage)}${parts ? `<small>${parts}</small>` : ""}`],
			[`الخمس الأولى: <span class="num">${fmt(c.first, 4)}</span> × نصف الأجر`, m(c.first_amount)],
			[`ما زاد: <span class="num">${fmt(c.rest, 4)}</span> × الأجر`, m(c.rest_amount)],
			["المكافأة الكاملة (المادة 84)", m(c.full)],
			[`سبب الانتهاء: ${esc(c.reason_label)}`, `${esc(c.fraction_label)} <small>(${esc(c.basis)})</small>`],
		];
		const lines = c.lines.filter((l) => l[2] || l[3]);
		const words = c.net >= 0 ? "صافي المستحق للموظف" : "صافي المستحق للشركة على الموظف";
		return `<article class="slip-print eos-print" aria-hidden="true">
			${!doc || doc.status !== "Approved" ? `<div class="sp-draft">${doc && doc.status === "Cancelled" ? "ملغاة" : "مسودة"}</div>` : ""}
			<header class="sp-head">
				<div><div class="sp-co">${esc(p.company || "")}</div>${p.tax_id ? `<div class="sp-muted">الرقم الضريبي <span class="num">${esc(p.tax_id)}</span></div>` : ""}
					<h1>مخالصة نهائية ومكافأة نهاية الخدمة</h1>
					<div class="sp-muted">${doc ? `رقم المخالصة <span class="num">${esc(doc.name)}</span> · ` : ""}التاريخ <span class="num">${esc((doc && doc.approved_on) || p.printed_on || "").slice(0, 10)}</span></div></div>
				${p.logo ? `<img src="${esc(p.logo)}" alt="">` : ""}
			</header>
			<div class="ep-info">${info.map(([k, v]) => `<div><span>${k}</span><b>${v}</b></div>`).join("")}</div>
			<div class="ep-grid">
				<section><h2>حساب مكافأة نهاية الخدمة</h2>
					<table>${calcRows.map(([k, v]) => `<tr><td>${k}</td><td class="n">${v}</td></tr>`).join("")}
					<tr class="ep-strong"><td>المكافأة المستحقة</td><td class="n">${m(c.due)}</td></tr></table></section>
				<section><h2>المخالصة النهائية</h2>
					<table><thead><tr><th>البند</th><th class="n">للموظف</th><th class="n">على الموظف</th></tr></thead>
					<tbody>${lines.map((l) => `<tr><td>${l[1] === "رصيد الحساب في الدفاتر" ? `${esc(l[0].replace(/^[^:]+:\s*/, ""))} <small>رصيد في الحسابات</small>` : esc(l[0])}</td><td class="n">${m(l[2])}</td><td class="n">${m(l[3])}</td></tr>`).join("")}</tbody>
					<tfoot><tr><td>الإجمالي</td><td class="n">${m(c.plus)}</td><td class="n">${m(c.minus)}</td></tr></tfoot></table></section>
			</div>
			<div class="sp-net"><div><span>${words}</span><b>${m(Math.abs(c.net))} ريال</b></div><p>${esc(c.net_words)}</p></div>
			<p class="ep-notes">${c.notes.map(esc).join(" ")} الأرصدة (العهد والسلف والمستحقات) من القيود المرحّلة على حساب الموظف حتى آخر يوم عمل.</p>
			<p class="ep-ack">أقر أنا <b>${esc(r.employee_name)}</b> باستلامي كامل مستحقاتي المذكورة أعلاه، وبأنه لا يوجد لي أي حقوق أو مطالبات أخرى لدى الشركة، وبتسليمي جميع العهد التي بحوزتي.</p>
			<div class="ep-sign"><div>الموظف</div><div>الموارد البشرية</div><div>الإدارة المالية</div><div>المدير العام</div></div>
			<footer class="sp-foot"><span class="num">${esc(doc ? doc.name : r.employee)}</span><span>طُبعت بواسطة ${esc(p.printed_by || "")} في <span class="num">${esc(p.printed_on || "")}</span></span></footer>
		</article>`;
	}


	async function viewReportAttendance(params) {
		const f = { month: params.get("month") || S.boot.today.slice(0, 7), department: params.get("department") || "",
			only_issues: params.get("only_issues") || "", employee: params.get("employee") || "" };
		const r = await api("report_attendance", { company: S.company, ...f });
		const o = { departments: r.departments || [] };
		const back = f.employee ? `<a href="#/reports/attendance?${reportQuery({ month: f.month })}">كل الموظفين</a> · ` : "";
		const html = `
		<div class="head no-print"><div><h1>${f.employee ? `كشف حضور ${esc(r.employee_name)}` : "تقرير الحضور الشهري"}</h1>
			<p>${back}${dates(r.subtitle)}${f.employee ? ` · <a href="#/employee/${encodeURIComponent(f.employee)}">ملف الموظف</a>` : ""}</p></div>
			${reportActions("attendance", { company: S.company, ...f })}</div>
		<form class="card rp-filters no-print" id="rf" novalidate>
			<div class="fields">
				<label class="field">الشهر<input type="month" name="month" value="${esc(f.month)}"></label>
				${f.employee ? "" : `<label class="field">القسم<select name="department"><option value="">كل الأقسام</option>${(o.departments || []).map((x) => `<option value="${esc(x)}" ${x === f.department ? "selected" : ""}>${esc(x.replace(/ - [^-]+$/, ""))}</option>`).join("")}</select></label>`}
			</div>
			<div class="rp-bar">${f.employee ? "<span></span>" : `<label class="check"><input type="checkbox" name="only_issues" ${f.only_issues ? "checked" : ""}> من لديه تأخير أو غياب أو أيام غير مسجّلة فقط</label>`}
				<button class="btn primary" type="submit">عرض</button></div>
		</form>
		${reportBody(r)}`;
		return [html, () => {
			const form = $("#rf");
			const go = () => {
				const v = { month: form.month.value, employee: f.employee };
				if (!f.employee) { v.department = form.department.value; v.only_issues = form.only_issues.checked ? 1 : ""; }
				location.hash = "#/reports/attendance?" + reportQuery(v);
			};
			form.onchange = go;
			form.onsubmit = (ev) => { ev.preventDefault(); go(); };
		}];
	}

	// ------------------------------------------------------------ letters
	// Templates with {{placeholders}} -> an issued letter, printed on the
	// company letterhead or on pre-printed company paper. See sahl_hr.letters.
	const HIJRI = new Intl.DateTimeFormat("ar-SA-u-ca-islamic-umalqura-nu-latn", { day: "numeric", month: "long", year: "numeric" });
	const hijriOf = (s) => { try { return s ? HIJRI.format(d(s)) : ""; } catch (e) { return ""; } };
	const LETTER_STATUS = { Issued: ["صادر", "blue"], Cancelled: ["ملغى", "red"] };
	const paper = () => localStorage.getItem("sahl_letter_paper") || "letterhead";

	// Text -> paragraphs: a blank line starts a paragraph, **text** is bold.
	function letterText(t) {
		return String(t || "").trim().split(/\n\s*\n/).filter((x) => x.trim()).map((para) =>
			`<p>${esc(para.trim()).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\{\{(.+?)\}\}/g, '<mark title="لم تُعبّأ">$1</mark>').replace(/\n/g, "<br>")}</p>`).join("");
	}

	function letterSheet(x, lh, co) {
		const ltr = x.direction === "ltr";
		const L = ltr ? { no: "Ref.", date: "Date", sign: "Signature", stamp: "Stamp" } : { no: "الرقم", date: "التاريخ", hijri: "الموافق", sign: "التوقيع", stamp: "الختم" };
		const head = lh && lh.header ? lh.header : `<div class="lt-plainhead">${co && co.company_logo ? `<img src="${esc(co.company_logo)}" alt="">` : ""}<b>${esc((co && co.company_name) || x.company || "")}</b></div>`;
		return `<article class="letter-sheet ${paper() === "plain" ? "plain" : ""} ${trBlock(x) ? "has-tr" : ""}" dir="${ltr ? "ltr" : "rtl"}">
			${x.status === "Cancelled" ? `<div class="sp-draft">ملغى</div>` : x.name ? "" : `<div class="sp-draft">معاينة</div>`}
			<header class="lt-head">${head}</header>
			<div class="lt-meta">
				<div>${L.no}: <span class="num">${esc(x.name || "—")}</span></div>
				<div>${L.date}: <span class="num">${esc(String(x.letter_date || "").replace(/-/g, "/"))}</span>${ltr ? "" : "م"}</div>
				${!ltr && x.hijri_date ? `<div>${L.hijri}: ${esc(x.hijri_date)}</div>` : ""}
			</div>
			${x.subject ? `<h1 class="lt-subject">${esc(x.subject)}</h1>` : ""}
			${x.addressee ? `<div class="lt-to">${letterText(x.addressee)}</div>` : ""}
			<div class="lt-body">${letterText(x.body)}</div>
			${x.closing ? `<div class="lt-closing">${letterText(x.closing)}</div>` : ""}
			${trBlock(x)}
			${x.signature ? `<div class="lt-sign"><div><b>${esc(x.signer_title || "")}</b><div>${esc(x.signer_name || "")}</div><div class="lt-line">${L.sign}:</div></div><div class="lt-stamp">${L.stamp}</div></div>` : ""}
			${x.acknowledgement ? (() => { const t = x.translation && x.lang_info, two = (a, b) => (t ? `${a} / <span dir="${t.dir}">${esc(b)}</span>` : a);
				return `<div class="lt-ack"><b>${ltr ? "Employee acknowledgement" : two("إقرار استلام", t && t.ack)}</b>
				<span>${ltr ? "Name" : two("الاسم", t && t.name)}: ${esc(x.employee_name || "")}</span><span>${ltr ? L.sign : two(L.sign, t && t.sign)}:</span><span>${ltr ? L.date : two(L.date, t && t.date)}:</span></div>`; })() : ""}
			<footer class="lt-foot">${lh && lh.footer ? lh.footer : ""}</footer>
		</article>`;
	}

	// The translation printed under the Arabic text (see sahl_hr.letter_i18n).
	function trBlock(x) {
		const t = x.translation, li = x.lang_info;
		if (!t || !li || !(t.body || "").trim()) return "";
		return `<section class="lt-tr lang-${esc(x.language || "")}" dir="${li.dir}" lang="${esc(x.language || "")}">
			<div class="lt-tr-head">${esc(li.title)}</div>
			${t.subject ? `<div class="lt-tr-subject">${esc(t.subject)}</div>` : ""}
			${t.addressee ? `<div class="lt-to">${letterText(t.addressee)}</div>` : ""}
			<div class="lt-body">${letterText(t.body)}</div>
			${t.closing ? `<div class="lt-closing">${letterText(t.closing)}</div>` : ""}
			<p class="lt-tr-note">${esc(li.note)}</p></section>`;
	}

	function paperSwitch() {
		const p = paper();
		return `<div class="chips" role="group" aria-label="نوع الورق">
			<button class="btn sm ${p === "letterhead" ? "primary" : ""}" type="button" data-paper="letterhead">بالترويسة</button>
			<button class="btn sm ${p === "plain" ? "primary" : ""}" type="button" data-paper="plain" title="للطباعة على ورق الشركة المطبوع: تُترك مساحة الترويسة فارغة">على ورق الشركة المطبوع</button></div>`;
	}
	function bindPaper(after) {
		$$("[data-paper]").forEach((b) => (b.onclick = () => {
			localStorage.setItem("sahl_letter_paper", b.dataset.paper);
			$$("[data-paper]").forEach((x) => x.classList.toggle("primary", x === b));
			$$(".letter-sheet").forEach((sh) => sh.classList.toggle("plain", b.dataset.paper === "plain"));
			if (after) after();
		}));
	}

	async function viewLetters(params) {
		const tab = params.get("tab") || "letters", txt = params.get("q") || "", tpl = params.get("template") || "";
		const x = await api("letters", { company: S.company, txt, template: tpl });
		const usable = x.templates.filter((t) => t.enabled && (x.can_salary || !t.salary));
		const link = (o) => "#/letters?" + new URLSearchParams({ tab, q: txt, template: tpl, ...o });
		const rows = x.letters.map((r) => `<tr>
			<td><a href="#/letter/${encodeURIComponent(r.name)}" class="num">${esc(r.name)}</a></td>
			<td><a href="#/employee/${encodeURIComponent(r.employee)}"><b>${esc(r.employee_name)}</b></a> <small class="num" style="color:var(--muted)">${esc(r.employee)}</small></td>
			<td>${esc(r.subject)}</td><td><span class="num">${esc(r.letter_date)}</span></td><td>${esc(r.issued_by || "")}</td>
			<td>${pill(...(LETTER_STATUS[r.status] || [r.status]))}</td>
			<td><a class="btn sm" href="#/letter/${encodeURIComponent(r.name)}">عرض وطباعة</a></td></tr>`).join("");
		const trows = x.templates.map((t) => `<tr>
			<td><a href="#/letters/template?id=${encodeURIComponent(t.name)}"><b>${esc(t.name)}</b></a></td><td>${esc(t.subject)}</td>
			<td>${t.salary ? pill("فيه الراتب", "violet") : ""}</td><td class="n">${fmt(t.uses)}</td>
			<td>${t.enabled ? pill("مفعّل", "blue") : pill("موقوف")}</td>
			<td><a class="btn sm" href="#/letters/template?id=${encodeURIComponent(t.name)}">تعديل</a></td></tr>`).join("");
		const html = `
		<div class="head"><div><h1>الخطابات</h1><p>شهادات الخبرة وتعريف الراتب والإنذارات وغيرها، تُطبع على ورق الشركة ويُحفظ لكل خطاب رقم ونسخة</p></div>
			<div class="actions">${x.can_edit && tab === "templates" ? `<a class="btn" href="#/letters/titles">ترجمة المسميات الوظيفية</a><a class="btn" href="#/letters/template">+ قالب جديد</a>` : ""}<a class="btn primary" href="#/letters/new">+ خطاب جديد</a></div></div>
		<div class="lt-quick">${usable.map((t) => `<a class="card" href="#/letters/new?template=${encodeURIComponent(t.name)}"><b>${esc(t.name)}</b><span>${esc(t.subject)}</span></a>`).join("")}</div>
		<nav class="tabs" aria-label="الخطابات">
			<a href="${link({ tab: "letters" })}" ${tab === "letters" ? 'aria-current="page"' : ""}>الخطابات الصادرة <span class="count">${fmt(x.letters.length)}</span></a>
			${x.can_edit ? `<a href="${link({ tab: "templates" })}" ${tab === "templates" ? 'aria-current="page"' : ""}>القوالب <span class="count">${fmt(x.templates.length)}</span></a>` : ""}</nav>
		<section class="card">${tab === "templates" && x.can_edit ? `
			<p class="hint" style="margin-bottom:10px">عدّل نص أي قالب أو أضف قالباً جديداً. الخطابات الصادرة لا تتغير بتعديل القالب.</p>
			<div class="table-wrap"><table class="t"><thead><tr><th>القالب</th><th>العنوان</th><th></th><th class="n">صدر منه</th><th>الحالة</th><th></th></tr></thead>
			<tbody>${trows || `<tr><td colspan="6" class="empty">لا توجد قوالب</td></tr>`}</tbody></table></div>` : `
			<form class="toolbar" id="lt-f"><input type="search" name="q" value="${esc(txt)}" placeholder="ابحث باسم الموظف أو رقمه أو رقم الخطاب">
				<select name="template"><option value="">كل الأنواع</option>${x.templates.map((t) => `<option ${t.name === tpl ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select>
				<button class="btn" type="submit">بحث</button></form>
			<div class="table-wrap"><table class="t"><thead><tr><th>الرقم</th><th>الموظف</th><th>الخطاب</th><th>التاريخ</th><th>أصدره</th><th>الحالة</th><th></th></tr></thead>
			<tbody>${rows || `<tr><td colspan="7" class="empty">لا توجد خطابات بعد. ابدأ من «خطاب جديد».</td></tr>`}</tbody></table></div>`}</section>`;
		return [html, () => {
			const f = $("#lt-f");
			if (f) f.onsubmit = (e) => { e.preventDefault(); location.hash = link({ q: f.q.value.trim(), template: f.template.value }); };
		}];
	}

	async function viewNewLetter(params) {
		const x = await api("letters", { company: S.company, txt: "~none~" });
		const usable = x.templates.filter((t) => t.enabled && (x.can_salary || !t.salary));
		let emp = params.get("employee") || "", empName = "";
		if (emp) { const hit = await api("letter_employees", { txt: emp }); const e = hit.find((r) => r.name === emp); empName = e ? e.employee_name : emp; }
		const tpl0 = params.get("template") || "";
		const html = `
		<div class="head no-print"><div><h1>خطاب جديد</h1><p><a href="#/letters">الخطابات</a> · اختر الموظف ونوع الخطاب، راجع النص، ثم أصدره</p></div>
			<div class="actions">${paperSwitch()}</div></div>
		<div class="lt-layout">
			<form class="card lt-form no-print" id="lf" novalidate>
				<div class="fields">
					<label class="field" style="position:relative">الموظف<input id="emp" autocomplete="off" value="${esc(empName)}" placeholder="الاسم أو الرقم أو رقم الهوية"><div class="suggest" id="emp-list" hidden></div></label>
					<label class="field">نوع الخطاب<select name="template"><option value="">اختر…</option>${usable.map((t) => `<option ${t.name === tpl0 ? "selected" : ""}>${esc(t.name)}</option>`).join("")}</select></label>
					<label class="field">التاريخ<input type="date" name="letter_date" value="${esc(S.boot.today)}"></label>
					<label class="field" id="lt-lang-f" hidden>الترجمة<select name="language"></select></label>
				</div>
				<div id="lt-ask"></div>
				<div id="lt-edit" hidden>
					<label class="field">العنوان<input name="subject"></label>
					<label class="field">موجّه إلى<textarea name="addressee" rows="2"></textarea></label>
					<label class="field">نص الخطاب <span class="hint">سطر فارغ = فقرة جديدة · **نص** = خط عريض</span><textarea name="body" rows="14"></textarea></label>
					<label class="field">الختام<input name="closing"></label>
					<details id="lt-tr-edit" hidden><summary class="hint" style="cursor:pointer">نص الترجمة</summary>
						<label class="field">العنوان<input data-tr="subject"></label>
						<label class="field">موجّه إلى<textarea data-tr="addressee" rows="2"></textarea></label>
						<label class="field">النص<textarea data-tr="body" rows="10"></textarea></label>
						<label class="field">الختام<input data-tr="closing"></label>
					</details>
					<div class="fields">
						<label class="field">الموقّع<input name="signer_name"></label>
						<label class="field">صفته<input name="signer_title"></label>
					</div>
					<label class="check"><input type="checkbox" name="signature"> مكان التوقيع والختم</label>
					<label class="check"><input type="checkbox" name="acknowledgement"> إقرار استلام من الموظف</label>
					<p class="hint" id="lt-manual" hidden>عدّلت النص يدوياً، فلن يتغير عند تعديل الحقول أعلاه. <button class="btn sm" type="button" id="lt-reset">إعادة النص من القالب</button></p>
					<div class="form-foot"><button class="btn primary" type="submit">إصدار الخطاب</button></div>
				</div>
			</form>
			<div class="lt-preview" id="lt-prev"><div class="card empty">اختر الموظف ونوع الخطاب لتظهر المعاينة هنا</div></div>
		</div>`;
		return [html, () => {
			const form = $("#lf");
			let picked = emp, prep = null, manual = false, extra = {}, trExtra = {}, lang = null, timer;
			const trVal = () => Object.fromEntries($$("[data-tr]").map((el) => [el.dataset.tr, el.value]));
			const val = () => ({
				language: lang || "", lang_info: prep && lang ? prep.lang_info : null, translation: prep && lang ? trVal() : null,
				name: "", status: "", company: prep && prep.company, employee_name: prep && prep.employee_name, direction: prep ? prep.direction : "rtl",
				letter_date: form.letter_date.value, hijri_date: hijriOf(form.letter_date.value),
				subject: form.subject.value, addressee: form.addressee.value, body: form.body.value, closing: form.closing.value,
				signer_name: form.signer_name.value, signer_title: form.signer_title.value,
				signature: form.signature.checked ? 1 : 0, acknowledgement: form.acknowledgement.checked ? 1 : 0,
			});
			const paint = () => { if (prep) $("#lt-prev").innerHTML = letterSheet(val(), prep.letterhead, prep.company_info); };
			const askBox = () => {
				const keys = [...new Set([...(prep.ask || []), ...(prep.missing || [])])];
				const li = lang && prep.lang_info;
				$("#lt-ask").innerHTML = keys.length ? `<fieldset class="lt-ask"><legend>بيانات يطلبها الخطاب</legend><div class="fields">${keys.map((k) =>
					`<label class="field">${esc(k)}<input data-key="${esc(k)}" value="${esc(extra[k] || "")}"></label>
					${li && !/تاريخ|يوم/.test(k) ? `<label class="field">${esc(k)} ب${esc(li.label)} <span class="hint">اختياري</span><input data-trkey="${esc(k)}" dir="${li.dir}" value="${esc(trExtra[k] || "")}" placeholder="يُكتب بالعربي إن تُرك فارغاً"></label>` : ""}`).join("")}</div></fieldset>` : "";
			};
			const load = async (keepFocus) => {
				if (!picked || !form.template.value) { $("#lt-edit").hidden = true; return; }
				try {
					prep = await api("letter_prepare", { employee: picked, template: form.template.value, letter_date: form.letter_date.value,
						hijri_date: hijriOf(form.letter_date.value), values: JSON.stringify(extra), language: lang === null ? "" : lang || "-", tr_values: JSON.stringify(trExtra) });
				} catch (e) { toast(e.message, true); return; }
				const langs = Object.entries(prep.all_languages || {}), langChanged = lang !== prep.language;
				lang = prep.language || "";
				$("#lt-lang-f").hidden = false;
				form.language.innerHTML = `<option value="-">بدون ترجمة</option>` + langs.map(([k, l]) => { const has = (prep.languages || {})[k];
					return `<option value="${k}" ${k === lang ? "selected" : ""} ${has ? "" : "disabled"}>${esc(l.label)} (${esc(l.native)})${has ? (k === prep.default_language ? " — لغة الموظف" : "") : " — لا توجد ترجمة في هذا القالب"}</option>`; }).join("");
				if (!lang) form.language.value = "-";
				$("#lt-tr-edit").hidden = !lang;
				if (lang) $$("[data-tr]").forEach((el) => { el.dir = prep.lang_info.dir; });
				if (!manual) {
					["subject", "addressee", "body", "closing"].forEach((k) => (form[k].value = prep[k] || ""));
					$$("[data-tr]").forEach((el) => (el.value = (prep.translation || {})[el.dataset.tr] || ""));
				}
				if (langChanged) keepFocus = false;
				if (!form.signer_title.value && !form.signer_name.value) { form.signer_name.value = prep.signer_name || ""; form.signer_title.value = prep.signer_title || ""; }
				form.signature.checked = !!prep.signature; form.acknowledgement.checked = !!prep.acknowledgement;
				if (!keepFocus) askBox();
				$("#lt-edit").hidden = false;
				paint();
			};
			bindEmpSearch($("#emp"), $("#emp-list"), (e) => { picked = e ? e.name : ""; if (e) { manual = false; load(); } }, "letter_employees");
			form.template.onchange = () => { manual = false; extra = {}; trExtra = {}; lang = null; $("#lt-manual").hidden = true; load(); };
			form.language.onchange = () => { manual = false; $("#lt-manual").hidden = true; lang = form.language.value === "-" ? "" : form.language.value; load(); };
			form.letter_date.onchange = () => load(true);
			$("#lt-ask").addEventListener("input", (e) => {
				const k = e.target.dataset.key, t = e.target.dataset.trkey; if (!k && !t) return;
				if (k) extra[k] = e.target.value; else trExtra[t] = e.target.value;
				clearTimeout(timer); timer = setTimeout(() => load(true), 350);
			});
			form.addEventListener("input", (e) => {
				if (["subject", "addressee", "body", "closing"].includes(e.target.name) || e.target.dataset.tr) { manual = true; $("#lt-manual").hidden = false; }
				if (!e.target.dataset.key && !e.target.dataset.trkey) paint();
			});
			form.addEventListener("change", (e) => { if (e.target.type === "checkbox") paint(); });
			$("#lt-reset").onclick = () => { manual = false; $("#lt-manual").hidden = true; load(true); };
			bindPaper(paint);
			form.onsubmit = async (ev) => {
				ev.preventDefault();
				if (!prep) return;
				const v = val();
				const left = (v.addressee + v.body + v.closing + v.subject + (v.translation ? Object.values(v.translation).join(" ") : "")).match(/\{\{(.+?)\}\}/g);
				if (left && !confirm(`ما زالت في النص حقول لم تُعبّأ: ${[...new Set(left)].join("، ")}. إصدار الخطاب كما هو؟`)) return;
				const btn = form.querySelector("[type=submit]");
				if (btn.disabled) return;
				btn.disabled = true;
				try {
					const name = await api("letter_issue", { data: JSON.stringify({ ...v, lang_info: undefined, employee: picked, template: form.template.value, values: extra }) }, true);
					toast("تم إصدار الخطاب");
					location.hash = `#/letter/${encodeURIComponent(name)}`;
				} catch (e) { toast(e.message, true); btn.disabled = false; }
			};
			if (picked && form.template.value) load();
		}];
	}

	async function viewLetterTitles() {
		const x = await api("letter_titles");
		const L = x.languages, order = x.order;
		const rows = x.titles.map((r, i) => `<tr><td><b>${esc(r.title)}</b> <small class="num" style="color:var(--muted)">${fmt(r.employees)}</small></td>
			${order.map((k) => `<td><input data-ti="${i}" data-tk="${k}" dir="${L[k].dir}" value="${esc(r.value[k] || "")}" class="${r.value[k] && r.value[k] === (r.builtin[k] || "") ? "" : r.value[k] ? "edited" : "empty"}"></td>`).join("")}</tr>`).join("");
		const missing = x.titles.filter((r) => order.some((k) => !r.value[k])).length;
		const html = `
		<div class="head"><div><h1>ترجمة المسميات الوظيفية</h1><p><a href="#/letters?tab=templates">قوالب الخطابات</a> · تُستخدم في الخطابات المترجمة بدل المسمى العربي</p></div>
			<div class="actions"><button class="btn primary" type="button" id="ti-save">حفظ</button></div></div>
		<section class="card">
			<p class="hint">المسميات المترجمة مسبقاً تظهر جاهزة، فعدّل ما يلزم. المسمى غير المترجم يُطبع بالعربي في الترجمة. ${missing ? `<b>${fmt(missing)}</b> مسمى ينقصه ترجمة بلغة واحدة على الأقل.` : ""}</p>
			<div class="table-wrap" style="margin-top:12px"><table class="t ti-t"><thead><tr><th>المسمى (عدد الموظفين)</th>${order.map((k) => `<th>${esc(L[k].label)}</th>`).join("")}</tr></thead><tbody>${rows}</tbody></table></div>
		</section>`;
		return [html, () => {
			$("#ti-save").onclick = async () => {
				const data = {};
				$$("[data-ti]").forEach((el) => { const t = x.titles[+el.dataset.ti].title; (data[t] = data[t] || {})[el.dataset.tk] = el.value; });
				try { await api("letter_titles_save", { data: JSON.stringify(data) }, true); toast("تم حفظ الترجمات"); show(); } catch (e) { toast(e.message, true); }
			};
		}];
	}

	async function viewLetter(id) {
		const x = await api("letter", { id });
		const html = `
		<div class="head no-print"><div><h1>${esc(x.subject)} <span class="num">${esc(x.name)}</span> ${pill(...(LETTER_STATUS[x.status] || [x.status]))}</h1>
			<p><a href="#/letters">الخطابات</a> · <a href="#/employee/${encodeURIComponent(x.employee)}">${esc(x.employee_name)}</a> · أصدره ${esc(x.issued_by || "")}
			${x.status === "Cancelled" ? ` · ألغاه ${esc(x.cancelled_by || "")} في <span class="num">${esc(String(x.cancelled_on || "").slice(0, 16))}</span>` : ""}</p></div>
			<div class="actions">${paperSwitch()}
				${x.can_cancel ? `<button class="btn danger" type="button" id="lt-cancel">إلغاء الخطاب</button>` : ""}
				<a class="btn" href="#/letters/new?${new URLSearchParams({ employee: x.employee, template: x.template || "" })}">خطاب مماثل</a>
				<button class="btn primary" type="button" data-print>طباعة / PDF</button></div></div>
		<div class="lt-preview">${letterSheet(x, x.letterhead, x.company_info)}</div>`;
		return [html, () => {
			bindPaper();
			const b = $("#lt-cancel");
			if (b) b.onclick = async () => {
				if (!confirm("إلغاء هذا الخطاب؟ يبقى محفوظاً بحالة «ملغى»، ويُطبع عليه «ملغى».")) return;
				try { await api("letter_cancel", { id: x.name }, true); toast("تم إلغاء الخطاب"); show(); } catch (e) { toast(e.message, true); }
			};
		}];
	}

	async function viewLetterTemplate(params) {
		const id = params.get("id") || "";
		const t = await api("letter_template", { id });
		const v = id ? t : { enabled: 1, signature: 1, direction: "rtl", sort_order: 50 };
		const chips = Object.entries(t.fields).map(([k, hint]) => `<button class="btn sm" type="button" data-ins="${esc(k)}" title="${esc(hint)}">${esc(k)}</button>`).join("");
		const html = `
		<div class="head"><div><h1>${id ? `قالب: ${esc(id)}` : "قالب خطاب جديد"}</h1><p><a href="#/letters?tab=templates">قوالب الخطابات</a></p></div>
			<div class="actions">${id ? `<button class="btn danger" type="button" id="tp-del">حذف</button>` : ""}</div></div>
		<div class="lt-layout">
			<form class="card lt-form" id="tf" novalidate>
				<div class="fields">
					<label class="field">اسم القالب<input name="template_name" value="${esc(v.template_name || "")}" required></label>
					<label class="field">العنوان المطبوع<input name="subject" value="${esc(v.subject || "")}" required></label>
					<label class="field">اللغة<select name="direction"><option value="rtl">عربي</option><option value="ltr" ${v.direction === "ltr" ? "selected" : ""}>English</option></select></label>
					<label class="field">الترتيب<input name="sort_order" type="number" value="${esc(v.sort_order || 0)}"></label>
				</div>
				<label class="field">موجّه إلى<textarea name="addressee" rows="2">${esc(v.addressee || "")}</textarea></label>
				<label class="field">نص الخطاب<textarea name="body" rows="16" required>${esc(v.body || "")}</textarea></label>
				<label class="field">الختام<input name="closing" value="${esc(v.closing || "")}"></label>
				<fieldset class="lt-ask"><legend>الترجمة بلغة الموظف</legend>
					<p class="hint">تُطبع تحت النص العربي، والعربي هو المعتمد. استخدم الحقول نفسها بأسمائها العربية مثل <code>{{الاسم}}</code>، وتُكتب قيمها بلغة الترجمة (المسمى والجنسية ومدة الخدمة). للمذكر والمؤنث: <code>{{he|she}}</code>. اترك النص فارغاً لإلغاء الترجمة بتلك اللغة.</p>
					<div class="chips" role="tablist">${Object.entries(t.languages || {}).map(([k, l], i) => `<button class="btn sm ${i ? "" : "primary"}" type="button" data-tl="${k}">${esc(l.label)}${(t.translations || {})[k] ? " ✓" : ""}</button>`).join("")}</div>
					${Object.entries(t.languages || {}).map(([k, l], i) => { const tr = (t.translations || {})[k] || {}; return `<div data-tlp="${k}" ${i ? "hidden" : ""} dir="${l.dir}">
						<label class="field">العنوان<input data-ttr="${k}.subject" value="${esc(tr.subject || "")}"></label>
						<label class="field">موجّه إلى<textarea data-ttr="${k}.addressee" rows="2">${esc(tr.addressee || "")}</textarea></label>
						<label class="field">النص<textarea data-ttr="${k}.body" rows="10">${esc(tr.body || "")}</textarea></label>
						<label class="field">الختام<input data-ttr="${k}.closing" value="${esc(tr.closing || "")}"></label></div>`; }).join("")}
				</fieldset>
				<label class="check"><input type="checkbox" name="enabled" ${v.enabled ? "checked" : ""}> مفعّل</label>
				<label class="check"><input type="checkbox" name="signature" ${v.signature ? "checked" : ""}> مكان التوقيع والختم</label>
				<label class="check"><input type="checkbox" name="acknowledgement" ${v.acknowledgement ? "checked" : ""}> إقرار استلام من الموظف (للإنذارات ولفت النظر)</label>
				<div class="form-foot"><button class="btn primary" type="submit">حفظ القالب</button></div>
			</form>
			<aside class="card lt-help">
				<h2>الحقول</h2>
				<p class="hint">اضغط حقلاً ليُضاف حيث المؤشر. تُعبّأ تلقائياً من بيانات الموظف.</p>
				<div class="chips">${chips}</div>
				<h2 style="margin-top:16px">المذكر والمؤنث</h2>
				<p class="hint"><code>{{يعمل|تعمل}}</code>: الكلمة الأولى للموظف، والثانية للموظفة.</p>
				<h2 style="margin-top:16px">حقول تُكتب عند الإصدار</h2>
				<p class="hint">أي اسم آخر بين قوسين، مثل <code>{{الغرض}}</code> أو <code>{{الجهة المقدمة لها}}</code>، يظهر خانةً يكتبها الموظف المختص عند إصدار الخطاب.</p>
				<h2 style="margin-top:16px">التنسيق</h2>
				<p class="hint">سطر فارغ يبدأ فقرة جديدة، و<code>**نص**</code> يجعله عريضاً. حقول الراتب والبنك لا يراها إلا من له صلاحية الرواتب.</p>
			</aside>
		</div>`;
		return [html, () => {
			const form = $("#tf");
			let last = form.body;
			form.addEventListener("focusin", (e) => { if (e.target.matches("textarea, input[name=closing], input[name=subject], input[data-ttr]")) last = e.target; });
			$$("[data-tl]").forEach((b) => (b.onclick = () => {
				$$("[data-tl]").forEach((x) => x.classList.toggle("primary", x === b));
				$$("[data-tlp]").forEach((p) => (p.hidden = p.dataset.tlp !== b.dataset.tl));
			}));
			$$("[data-ins]").forEach((b) => (b.onclick = () => {
				const s = last.selectionStart ?? last.value.length, ins = `{{${b.dataset.ins}}}`;
				last.value = last.value.slice(0, s) + ins + last.value.slice(last.selectionEnd ?? s);
				last.focus(); last.selectionStart = last.selectionEnd = s + ins.length;
			}));
			form.onsubmit = async (e) => {
				e.preventDefault();
				const data = Object.fromEntries(new FormData(form));
				["enabled", "signature", "acknowledgement"].forEach((k) => (data[k] = form[k].checked ? 1 : 0));
				data.translations = {};
				$$("[data-ttr]").forEach((el) => { const [l, f] = el.dataset.ttr.split("."); (data.translations[l] = data.translations[l] || {})[f] = el.value; });
				data.name = id;
				try { const name = await api("letter_template_save", { data: JSON.stringify(data) }, true); toast("تم حفظ القالب"); location.hash = `#/letters/template?id=${encodeURIComponent(name)}`; if (name === id) show(); }
				catch (err) { toast(err.message, true); }
			};
			const del = $("#tp-del");
			if (del) del.onclick = async () => {
				if (!confirm("حذف القالب؟ إن صدرت منه خطابات فسيُوقف بدل حذفه، وتبقى الخطابات كما هي.")) return;
				try { const r = await api("letter_template_delete", { id }, true); toast(r === "disabled" ? "صدرت منه خطابات، فأُوقف بدل حذفه" : "تم حذف القالب"); location.hash = "#/letters?tab=templates"; }
				catch (err) { toast(err.message, true); }
			};
		}];
	}

	// ------------------------------------------------------------ leave form
	// One printed request for a leave saved as several applications (split at
	// a period end, or annual then unpaid). See sahl_hr.leave_form.
	const ymd = (s) => String(s || "").replace(/-/g, "/");
	function leaveFormSheet(x, parts) {
		const e = x.employee, first = parts[0], last = parts[parts.length - 1];
		const total = parts.reduce((s, p) => s + Number(p.days || 0), 0);
		const open = parts.some((p) => p.status === "Open");
		const reasons = [...new Set(parts.map((p) => p.description.trim()).filter(Boolean))];
		const back = addDays(last.to_date, 1);
		const cell = (k, v) => `<div><span>${k}</span><b>${v ? esc(v) : "&nbsp;"}</b></div>`;
		const box = (title, name) => `<div class="lf-box"><b>${title}</b><div>الاسم: ${name ? esc(name) : ""}</div><div>التوقيع:</div><div>التاريخ:</div></div>`;
		const lh = x.letterhead, co = x.company_info;
		const head = lh && lh.header ? lh.header : `<div class="lt-plainhead">${co && co.company_logo ? `<img src="${esc(co.company_logo)}" alt="">` : ""}<b>${esc((co && co.company_name) || x.company || "")}</b></div>`;
		return `<article class="letter-sheet lf ${paper() === "plain" ? "plain" : ""}" dir="rtl">
			<header class="lt-head">${head}</header>
			<div class="lt-meta">
				<div>رقم الطلب: <span class="num">${esc(first.name)}</span>${parts.length > 1 ? ` <small>(${fmt(parts.length)} قيود)</small>` : ""}</div>
				<div>تاريخ الطلب: <span class="num">${esc(ymd(first.posting_date))}</span>م</div>
				${first.posting_date ? `<div>الموافق: ${esc(hijriOf(first.posting_date))}</div>` : ""}
				<div>حالة الطلب: <b>${open ? "بانتظار الاعتماد" : "معتمد"}</b></div>
			</div>
			<h1 class="lt-subject">نموذج طلب إجازة</h1>
			<h2 class="lf-h">بيانات الموظف</h2>
			<div class="lf-grid">${cell("الاسم", e.employee_name)}${cell("الرقم الوظيفي", e.name)}${cell("المسمى الوظيفي", e.designation)}${cell("القسم", e.department)}
				${cell("الجنسية", e.nationality)}${cell("رقم الهوية / الإقامة", e.id_number)}${cell("تاريخ المباشرة", ymd(e.date_of_joining))}${cell("الجوال", e.mobile)}</div>
			<h2 class="lf-h">تفاصيل الإجازة</h2>
			<table class="lf-t"><thead><tr><th>نوع الإجازة</th><th>من</th><th>إلى</th><th>الأيام</th></tr></thead><tbody>
				${parts.map((p) => `<tr><td>${esc(p.leave_type)}${p.half_day ? " (نصف يوم)" : ""}</td><td><span class="num">${esc(ymd(p.from_date))}</span></td><td><span class="num">${esc(ymd(p.to_date))}</span></td><td><span class="num">${fmt(p.days)}</span></td></tr>`).join("")}
			</tbody>${parts.length > 1 ? `<tfoot><tr><td>المجموع</td><td><span class="num">${esc(ymd(first.from_date))}</span></td><td><span class="num">${esc(ymd(last.to_date))}</span></td><td><span class="num">${fmt(total)}</span></td></tr></tfoot>` : ""}</table>
			<p class="lf-sum">مدة الإجازة <b class="num">${fmt(total)}</b> يوماً، من <b class="num">${esc(ymd(first.from_date))}</b> إلى <b class="num">${esc(ymd(last.to_date))}</b>، وتاريخ العودة إلى العمل <b class="num">${esc(ymd(back))}</b> (${esc(AR_DOW.format(d(back)))}).</p>
			${reasons.length ? `<div class="lf-line"><span>سبب الإجازة / ملاحظات:</span> ${reasons.map(esc).join("<br>")}</div>` : `<div class="lf-line"><span>سبب الإجازة / ملاحظات:</span></div>`}
			<div class="lf-line"><span>العنوان ورقم التواصل أثناء الإجازة:</span></div>
			<div class="lf-line"><span>الموظف البديل خلال الإجازة:</span></div>
			<div class="lf-boxes">${box("مقدّم الطلب", e.employee_name)}${box("المدير المباشر", "")}${box(esc(x.signer.title || "الموارد البشرية"), x.signer.name)}</div>
			<footer class="lt-foot">${lh && lh.footer ? lh.footer : ""}</footer>
		</article>`;
	}

	async function viewLeaveForm(id) {
		const x = await api("leave_form", { name: id });
		const on = x.parts.map((p) => p.together);
		const extra = x.parts.some((p) => !p.together);
		const LS = LEAVE_STATUS;
		const html = `
		<div class="head no-print"><div><h1>طلب إجازة: ${esc(x.employee.employee_name)}</h1>
			<p><a href="#/employee/${encodeURIComponent(x.employee.name)}?tab=leaves">إجازات الموظف</a></p></div>
			<div class="actions">${paperSwitch()}<button class="btn primary" type="button" data-print>طباعة / PDF</button></div></div>
		${extra ? `<section class="card no-print" style="margin-bottom:16px"><h2>الإجازات المتصلة</h2>
			<p class="hint">للموظف إجازات متصلة بهذه الإجازة بلا فاصل، سُجّلت في وقت آخر. اختر ما يدخل في الطلب المطبوع.</p>
			<div class="lf-pick">${x.parts.map((p, i) => `<label><input type="checkbox" data-part="${i}" ${p.together ? "checked disabled" : ""}>
				${esc(p.leave_type)} <span class="num">${esc(p.from_date)} → ${esc(p.to_date)}</span> (<span class="num">${fmt(p.days)}</span> يوم) ${pill(...(LS[p.status] || [p.status]))}</label>`).join("")}</div></section>` : ""}
		<div class="lt-preview" id="lf-prev"></div>`;
		return [html, () => {
			const paint = () => { $("#lf-prev").innerHTML = leaveFormSheet(x, x.parts.filter((p, i) => on[i])); };
			// Keep the printed parts one unbroken stretch: ticking a far leave takes the ones between too.
			$$("[data-part]").forEach((b) => (b.onchange = () => {
				const k = +b.dataset.part, core = x.parts.findIndex((p) => p.together);
				x.parts.forEach((p, i) => {
					if (p.together) return;
					const sameSide = (i - core) * (k - core) > 0;
					if (!sameSide) return;
					const far = Math.abs(i - core) > Math.abs(k - core), here = i === k;
					if (b.checked && !far) on[i] = true;
					if (!b.checked && (far || here)) on[i] = false;
				});
				$$("[data-part]").forEach((c) => (c.checked = on[+c.dataset.part]));
				paint();
			}));
			bindPaper();
			paint();
		}];
	}

	// --------------------------------------------------------------- router
	const VIEWS = {
		"": viewHome, requests: viewRequests, employees: viewEmployees, "employees/new": viewNewEmployee,
		settings: viewSettings, "leaves/new": viewNewLeave, "advances/new": viewNewAdvance,
		attendance: viewAttendance, payroll: viewPayroll, gosi: viewGosi, alerts: viewAlerts,
		"payroll/groups": viewGroups, contracts: viewContracts, "leaves/year": viewLeaveYear,
		reports: viewReports, "reports/employee": viewReportEmployee, "reports/leaves": viewReportLeaves, "reports/financial": viewReportFinancial, "reports/attendance": viewReportAttendance, eos: viewEosList, "eos/calc": viewEos,
		letters: viewLetters, "letters/new": viewNewLetter, "letters/template": viewLetterTemplate, "letters/titles": viewLetterTitles,
	};
	let seq = 0;

	async function show() {
		const { path, params } = route();
		let view = VIEWS[path];
		if (!view && path.startsWith("employee/")) { const id = decodeURIComponent(path.slice(9)); view = (pp) => viewProfile(id, pp); }
		if (!view && path.startsWith("slip/")) { const id = decodeURIComponent(path.slice(5)); view = () => viewSlip(id); }
		if (!view && path.startsWith("letter/")) { const id = decodeURIComponent(path.slice(7)); view = () => viewLetter(id); }
		if (!view && path.startsWith("leave/")) { const id = decodeURIComponent(path.slice(6)); view = () => viewLeaveForm(id); }
		view = view || viewHome;
		const key = path.startsWith("slip/") ? "slip" : path.startsWith("letter/") ? "letter" : path.startsWith("leave/") ? "leave" : path;
		if (!opens(key)) view = () => `<div class="card err-box">ليست لديك صلاحية لهذه الصفحة. اطلب من مدير الموارد البشرية إضافة الدور المناسب لحسابك.</div>`;
		const my = ++seq;
		renderSide();
		main.innerHTML = `<div class="loading">جارٍ التحميل…</div>`;
		try {
			const out = await view(params);
			if (my !== seq) return;
			const [html, after] = Array.isArray(out) ? out : [out, null];
			main.innerHTML = html;
			if (after) after();
			document.title = (($("h1", main) || {}).textContent || "سهل") + " — سهل";
			window.scrollTo(0, 0);
		} catch (e) {
			if (my !== seq) return;
			main.innerHTML = `<div class="card err-box">تعذّر تحميل الصفحة: ${esc(e.message)}</div>`;
		}
	}

	async function refreshBoot() { S.boot = await api("boot"); }

	async function start() {
		try {
			await refreshBoot();
		} catch (e) {
			main.innerHTML = `<div class="card err-box">${esc(e.message)}</div>`;
			return;
		}
		const saved = localStorage.getItem("sahl.company");
		S.company = S.boot.companies.includes(saved) ? saved : S.boot.company;
		window.addEventListener("hashchange", show);
		show();
		// side counts when the first page is not the dashboard (which sets them itself)
		if (route().path) api("dashboard", { company: S.company }).then((x) => { S.counts = { active: x.active, pending: x.pending, alerts: x.alert_count }; renderSide(); }).catch(() => {});
	}

	start();
})();
