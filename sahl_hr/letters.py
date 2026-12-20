"""HR letters: experience and salary certificates, warnings and the rest.

A template is plain text with placeholders:

- {{الاسم}}, {{رقم الهوية}}, ...: filled from the employee (FIELDS below).
- {{يعمل|تعمل}}: the first word for a man, the second for a woman.
- Any other {{name}}: asked for when the letter is issued (e.g. {{الغرض}}).

An issued letter keeps its final text, so a reprint is always identical. It is
printed on the company's letterhead (its ERPNext Letter Head), or on blank
space for pre-printed company paper.
"""

from __future__ import annotations

import json
import re

import frappe
from frappe.utils import add_days, cint, flt, getdate, now_datetime, today

from sahl_hr import api
from sahl_hr import letter_i18n as I18N

TEMPLATE = "Sahl Letter Template"
LETTER = "Sahl Letter"
ROLE = "خطابات"
KEY = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")

# Placeholder -> what it is, for the template editor. Salary ones need the payroll section.
FIELDS = {
	"الاسم": "اسم الموظف", "الرقم الوظيفي": "رقم الموظف", "المسمى الوظيفي": "الوظيفة", "القسم": "القسم",
	"الجنسية": "الجنسية", "نوع الهوية": "هوية وطنية / إقامة", "رقم الهوية": "رقم الهوية أو الإقامة", "رقم الجواز": "رقم جواز السفر",
	"تاريخ المباشرة": "تاريخ التعيين", "تاريخ نهاية الخدمة": "تاريخ ترك العمل، أو «تاريخه» لمن على رأس العمل",
	"مدة الخدمة": "مثال: 3 سنوات و4 أشهر", "الشركة": "اسم الشركة", "السجل التجاري": "رقم السجل التجاري", "الرقم الضريبي": "الرقم الضريبي",
	"إجمالي الراتب": "الراتب الشهري الإجمالي", "إجمالي الراتب كتابة": "الإجمالي بالحروف", "تفاصيل الراتب": "سطر لكل بند غير صفري",
	"الراتب الأساسي": "", "بدل السكن": "", "بدل النقل": "", "بدلات أخرى": "",
	"البنك": "بنك الموظف", "الآيبان": "رقم الآيبان", "تاريخ الخطاب": "", "التاريخ الهجري": "", "رقم الخطاب": "يظهر بعد الإصدار",
}
SALARY = {"إجمالي الراتب", "إجمالي الراتب كتابة", "تفاصيل الراتب", "الراتب الأساسي", "بدل السكن", "بدل النقل", "بدلات أخرى", "البنك", "الآيبان"}


def can_salary():
	return api.can("payroll")


# ------------------------------------------------------------------ setup


def ensure_setup():
	"""The «خطابات» role and the standard templates, once per site (also on
	first use, since a GET request is not committed by Frappe)."""
	if frappe.db.exists("Role", ROLE) and frappe.db.get_default("sahl_letters_seeded"):
		return
	if not frappe.db.exists("Role", ROLE):
		frappe.get_doc({"doctype": "Role", "role_name": ROLE, "desk_access": 1}).insert(ignore_permissions=True)
	for i, t in enumerate(DEFAULTS, 1):
		if not frappe.db.exists(TEMPLATE, t["template_name"]):
			tr = I18N.TEMPLATES.get(t["template_name"])
			frappe.get_doc({"doctype": TEMPLATE, "sort_order": i, "enabled": 1, "signature": 1, **t,
							"translations": json.dumps(tr, ensure_ascii=False) if tr else None}).insert(ignore_permissions=True)
	frappe.db.set_default("sahl_letters_seeded", "1")
	frappe.db.commit()  # nosemgrep: frappe-manual-commit


# ------------------------------------------------------------------ values


def company_names():
	"""Company -> the name printed in letters. Set in Sahl settings; by default
	the company name without its trailing number («... الصناعية 559»)."""
	saved = frappe.parse_json(frappe.db.get_single_value("Sahl HR Settings", "letter_company_names") or "{}") or {}
	out = {}
	for c in frappe.get_all("Company", fields=["name", "company_name"]):
		out[c.name] = (saved.get(c.name) or "").strip() or re.sub(r"\s*\d+\s*$", "", c.company_name or c.name)
	return out


def company_name(company):
	return company_names().get(company) or company


def _date(d):
	return getdate(d).strftime("%Y/%m/%d") if d else ""


def _period(start, end):
	from dateutil.relativedelta import relativedelta

	d = relativedelta(getdate(add_days(end, 1)), getdate(start))
	parts = []
	for n, one, two, few, many in ((d.years, "سنة", "سنتان", "سنوات", "سنة"), (d.months, "شهر", "شهران", "أشهر", "شهراً"), (d.days, "يوم", "يومان", "أيام", "يوماً")):
		if n:
			parts.append(one if n == 1 else two if n == 2 else f"{n} {few if n <= 10 else many}")
	return " و".join(parts) or "أقل من يوم"


def employee_values(employee, letter_date=None, hijri=None):
	e = frappe.get_doc("Employee", employee)
	co = frappe.db.get_value("Company", e.company, ["company_name", "tax_id", "custom_commercial_registration_number"], as_dict=True) or {}
	day = getdate(letter_date or today())
	left = e.relieving_date and getdate(e.relieving_date) <= day
	id_type = e.get("custom_id_type")
	v = {
		"الاسم": e.employee_name, "الرقم الوظيفي": e.name, "المسمى الوظيفي": e.designation or "", "القسم": (e.department or "").rsplit(" - ", 1)[0],
		"الجنسية": e.get("custom_nationality") or "", "نوع الهوية": "هوية وطنية" if id_type == "National ID" else "إقامة" if id_type == "Iqama" else "هوية",
		"رقم الهوية": e.get("custom_id_number") or "", "رقم الجواز": e.passport_number or "",
		"تاريخ المباشرة": _date(e.date_of_joining), "تاريخ نهاية الخدمة": _date(e.relieving_date) if left else "تاريخه",
		"مدة الخدمة": _period(e.date_of_joining, e.relieving_date if left else day) if e.date_of_joining else "",
		"الشركة": company_name(e.company), "السجل التجاري": co.get("custom_commercial_registration_number") or "", "الرقم الضريبي": co.get("tax_id") or "",
		"تاريخ الخطاب": _date(day), "التاريخ الهجري": hijri or "", "رقم الخطاب": "",
	}
	if can_salary():
		from sahl_hr.eos import _wage

		total, parts = _wage(e.name, e.relieving_date if left else day)
		names = {"الأساسي": "الراتب الأساسي", "السكن": "بدل السكن", "النقل": "بدل النقل", "بدلات أخرى": "بدلات أخرى"}
		v.update({names[k]: f"{flt(x):,.2f}" for k, x in parts.items()})
		v["إجمالي الراتب"] = f"{total:,.2f}" if total else ""
		v["إجمالي الراتب كتابة"] = api._amount_words_ar(total) if total else ""
		v["تفاصيل الراتب"] = "\n".join(f"- {names[k]}: {flt(x):,.2f} ريال" for k, x in parts.items() if flt(x))
		v["البنك"] = e.bank_name or ""
		v["الآيبان"] = e.get("iban") or e.bank_ac_no or ""
	return e, v


def fill(text, values, female):
	"""Replace placeholders. Returns (text, missing keys)."""
	missing = []

	def one(m):
		key = m.group(1)
		if "|" in key:
			male, _, fem = key.partition("|")
			return (fem if female else male).strip()
		val = values.get(key)
		if val in (None, ""):
			missing.append(key)
			return "{{" + key + "}}"
		return str(val)

	return KEY.sub(one, text or ""), missing


def keys_of(*texts):
	"""Placeholders the user must type in (not from the employee, not gendered)."""
	out = []
	for t in texts:
		for k in KEY.findall(t or ""):
			if "|" not in k and k not in FIELDS and k not in out:
				out.append(k)
	return out


# ------------------------------------------------------------------ endpoints


def templates(all=0):
	ensure_setup()
	rows = frappe.get_all(TEMPLATE, filters=None if cint(all) else {"enabled": 1},
						  fields=["name", "subject", "addressee", "enabled", "sort_order", "body", "closing"], order_by="sort_order asc, name asc")
	for r in rows:
		r.salary = bool(SALARY & set(KEY.findall((r.body or "") + (r.closing or "") + (r.addressee or ""))))
		r.uses = frappe.db.count(LETTER, {"template": r.name})
		del r["body"], r["closing"]
	return rows


def template(name):
	ensure_setup()
	doc = frappe.get_doc(TEMPLATE, name)
	return {**doc.as_dict(), "fields": FIELDS, "translations": I18N.template_translations(doc), "languages": I18N.info()}


def template_fields():
	return {"fields": FIELDS, "salary": sorted(SALARY)}


def template_save(data):
	d = frappe._dict(frappe.parse_json(data))
	name = (d.get("template_name") or "").strip()
	if not name or not (d.get("subject") or "").strip() or not (d.get("body") or "").strip():
		frappe.throw("أدخل اسم القالب والعنوان والنص")
	old = d.get("name")
	doc = frappe.get_doc(TEMPLATE, old) if old else frappe.new_doc(TEMPLATE)
	if old and old != name:
		if frappe.db.exists(TEMPLATE, name):
			frappe.throw("يوجد قالب بهذا الاسم")
		frappe.rename_doc(TEMPLATE, old, name, force=True)
		doc = frappe.get_doc(TEMPLATE, name)
	doc.template_name = name
	for k in ("subject", "addressee", "body", "closing"):
		doc.set(k, (d.get(k) or "").strip())
	doc.direction = "ltr" if d.get("direction") == "ltr" else "rtl"
	for k in ("enabled", "signature", "acknowledgement"):
		doc.set(k, cint(d.get(k)))
	doc.sort_order = cint(d.get("sort_order"))
	if d.get("translations") is not None:
		doc.translations = json.dumps(I18N.clean(frappe.parse_json(d.get("translations"))), ensure_ascii=False)
	doc.save(ignore_permissions=True) if old else doc.insert(ignore_permissions=True)
	return doc.name


def template_delete(name):
	if frappe.db.count(LETTER, {"template": name}):
		frappe.db.set_value(TEMPLATE, name, "enabled", 0)
		return "disabled"
	frappe.delete_doc(TEMPLATE, name, ignore_permissions=True)
	return "deleted"


def _signer():
	s = frappe.get_single("Sahl HR Settings")
	return s.get("letter_signer_name") or "", s.get("letter_signer_title") or "مدير الموارد البشرية"


def prepare(employee, template, letter_date=None, hijri=None, values=None, language=None, tr_values=None):
	"""The letter text for an employee, ready to review before issuing, with its
	translation when the template has one in the chosen language (by default the
	employee's, from the nationality; "-" for none)."""
	t = frappe.get_doc(TEMPLATE, template)
	used = set(KEY.findall((t.body or "") + (t.closing or "") + (t.addressee or "")))
	if used & SALARY and not can_salary():
		frappe.throw("هذا الخطاب فيه بيانات الراتب، ويحتاج صلاحية الرواتب", frappe.PermissionError)
	e, v = employee_values(employee, letter_date, hijri)
	extra = {k: str(x) for k, x in (frappe.parse_json(values) or {}).items() if str(x or "").strip()}
	v.update(extra)
	female = e.gender == "Female"
	out, missing = {}, []
	for k in ("addressee", "body", "closing"):
		out[k], m = fill(t.get(k), v, female)
		missing += [x for x in m if x not in missing]
	available = I18N.template_translations(t)
	lang = language if language in available else "" if language else I18N.default_lang(e.get("custom_nationality"), available)
	translation = None
	if lang:
		day = getdate(letter_date or today())
		left = bool(e.relieving_date and getdate(e.relieving_date) <= day)
		tv = I18N.values(v, e, lang, left, day)
		tv.update({k: str(x) for k, x in (frappe.parse_json(tr_values) or {}).items() if str(x or "").strip()})
		tr = available[lang]
		translation = {k: fill(tr.get(k), tv, female)[0] for k in ("subject", "addressee", "body", "closing")}
	signer_name, signer_title = _signer()
	return {
		**out, "subject": fill(t.subject, v, female)[0], "direction": t.direction or "rtl",
		"signature": t.signature, "acknowledgement": t.acknowledgement, "template": t.name,
		"employee": e.name, "employee_name": e.employee_name, "company": e.company, "status": e.status,
		"ask": keys_of(t.addressee, t.body, t.closing, t.subject), "missing": [m for m in missing if m != "رقم الخطاب"],
		"signer_name": signer_name, "signer_title": signer_title,
		"letterhead": letterhead(e.company), "company_info": _company(e.company),
		"languages": {k: I18N.info()[k] for k in available}, "all_languages": I18N.info(), "language": lang, "translation": translation,
		"lang_info": I18N.info().get(lang), "default_language": I18N.default_lang(e.get("custom_nationality"), available),
	}


def issue(data):
	d = frappe._dict(frappe.parse_json(data))
	if not d.get("employee") or not d.get("template") or not (d.get("body") or "").strip():
		frappe.throw("اختر الموظف والقالب")
	p = prepare(d.employee, d.template, d.get("letter_date"), d.get("hijri_date"), d.get("values"), d.get("language") or "-")  # permission + employee checks
	lang = d.get("language") if d.get("language") in p["languages"] else ""
	tr = (frappe.parse_json(d.get("translation")) or {}) if lang else {}
	tr = {k: (tr.get(k) or "").strip() for k in ("subject", "addressee", "body", "closing")} if (tr.get("body") or "").strip() else None
	doc = frappe.get_doc({
		"doctype": LETTER, "employee": d.employee, "employee_name": p["employee_name"], "company": p["company"], "template": d.template,
		"subject": (d.get("subject") or p["subject"]).strip(), "letter_date": getdate(d.get("letter_date") or today()),
		"hijri_date": d.get("hijri_date") or "", "direction": p["direction"],
		"addressee": (d.get("addressee") or "").strip(), "body": d.body.strip(), "closing": (d.get("closing") or "").strip(),
		"signature": cint(d.get("signature")), "acknowledgement": cint(d.get("acknowledgement")),
		"signer_name": (d.get("signer_name") or "").strip(), "signer_title": (d.get("signer_title") or "").strip(),
		"values": json.dumps(frappe.parse_json(d.get("values")) or {}, ensure_ascii=False),
		"language": lang if tr else "", "translation": json.dumps(tr, ensure_ascii=False) if tr else None,
		"issued_by": frappe.db.get_value("User", frappe.session.user, "full_name") or frappe.session.user, "status": "Issued",
	}).insert(ignore_permissions=True)
	# {{رقم الخطاب}} is known only now
	def number(text):
		return KEY.sub(lambda m: doc.name if m.group(1) == "رقم الخطاب" else m.group(0), text or "")

	for k in ("addressee", "body", "closing"):
		if "رقم الخطاب" in (doc.get(k) or ""):
			doc.db_set(k, number(doc.get(k)))
	if tr and "رقم الخطاب" in doc.translation:
		doc.db_set("translation", json.dumps({k: number(x) for k, x in tr.items()}, ensure_ascii=False))
	return doc.name


def letterhead(company):
	from frappe.utils.html_utils import sanitize_html

	name = frappe.db.get_value("Company", company, "default_letter_head") or frappe.db.get_value("Letter Head", {"is_default": 1, "disabled": 0})
	if not name:
		return None
	lh = frappe.db.get_value("Letter Head", name, ["content", "footer"], as_dict=True) or {}
	return {"header": sanitize_html(lh.get("content") or ""), "footer": sanitize_html(lh.get("footer") or "")}


def _company(company):
	co = frappe.db.get_value("Company", company, ["company_name", "company_logo"], as_dict=True) or {}
	return {**co, "company_name": company_name(company)}


def get(name):
	doc = frappe.get_doc(LETTER, name)
	t = frappe.db.get_value(TEMPLATE, doc.template, ["body", "closing", "addressee"], as_dict=True) if doc.template else None
	if t and SALARY & set(KEY.findall((t.body or "") + (t.closing or "") + (t.addressee or ""))) and not can_salary():
		frappe.throw("هذا الخطاب فيه بيانات الراتب، ويحتاج صلاحية الرواتب", frappe.PermissionError)
	tr = frappe.parse_json(doc.get("translation") or "null") if doc.get("language") else None
	return {**doc.as_dict(), "letterhead": letterhead(doc.company), "company_info": _company(doc.company),
			"translation": tr, "lang_info": I18N.info().get(doc.language) if tr else None,
			"can_cancel": api.can("manager") and doc.status == "Issued"}


def cancel(name):
	doc = frappe.get_doc(LETTER, name)
	if doc.status != "Issued":
		frappe.throw("الخطاب ملغى من قبل")
	doc.status = "Cancelled"
	doc.cancelled_by = frappe.db.get_value("User", frappe.session.user, "full_name") or frappe.session.user
	doc.cancelled_on = now_datetime()
	doc.save(ignore_permissions=True)
	return True


def listing(company=None, txt=None, template=None, employee=None, limit=200):
	ensure_setup()
	f = {}
	if company:
		f["company"] = company
	if template:
		f["template"] = template
	if employee:
		f["employee"] = employee
	of = {"employee_name": ["like", f"%{txt}%"], "employee": ["like", f"%{txt}%"], "name": ["like", f"%{txt}%"]} if txt else None
	return frappe.get_all(LETTER, filters=f, or_filters=of, fields=["name", "employee", "employee_name", "subject", "template", "letter_date", "status", "issued_by"],
						  order_by="creation desc", limit=cint(limit) or 200)


def search_employees(txt="", company=None):
	"""Letters are also for people who left (experience certificates)."""
	like = f"%{txt}%"
	f = {"company": company} if company else {}
	return frappe.get_all("Employee", filters=f, or_filters={"name": ["like", like], "employee_name": ["like", like], "custom_id_number": ["like", like]},
						  fields=["name", "employee_name", "designation", "status"], order_by="status asc, employee_name asc", limit=12)


# ------------------------------------------------------------------ standard templates

_GIVEN = "وقد أُعطيت {{له|لها}} هذه الشهادة بناءً على {{طلبه|طلبها}}، دون أدنى مسؤولية على الشركة تجاه الغير."
_WHO = "{{السيد|السيدة}} / {{الاسم}}، الجنسية: {{الجنسية}}، بموجب {{نوع الهوية}} رقم ({{رقم الهوية}})"
_TO_EMP = "{{السيد|السيدة}} / {{الاسم}}   {{المحترم|المحترمة}}\nالرقم الوظيفي: {{الرقم الوظيفي}}"
_HELLO = "السلام عليكم ورحمة الله وبركاته، وبعد:\n\n"

DEFAULTS = [
	{"template_name": "شهادة خبرة", "subject": "شهادة خبرة", "addressee": "إلى من يهمه الأمر",
	 "body": f"تشهد {{{{الشركة}}}} بأن {_WHO}، {{{{قد عمل|قد عملت}}}} لدينا بوظيفة ({{{{المسمى الوظيفي}}}}) خلال الفترة من {{{{تاريخ المباشرة}}}} حتى {{{{تاريخ نهاية الخدمة}}}}، بمدة خدمة إجمالية قدرها {{{{مدة الخدمة}}}}.\n\n"
			 "وقد {{كان|كانت}} خلال فترة {{عمله|عملها}} لدينا مثالاً للجدية والأمانة وحسن السلوك.\n\n" + _GIVEN,
	 "closing": "مع تمنياتنا {{له|لها}} بالتوفيق والنجاح."},
	{"template_name": "تعريف بالراتب", "subject": "تعريف بالراتب", "addressee": "إلى من يهمه الأمر",
	 "body": f"تفيد {{{{الشركة}}}} بأن {_WHO}، {{{{يعمل|تعمل}}}} لدينا بوظيفة ({{{{المسمى الوظيفي}}}}) منذ تاريخ {{{{تاريخ المباشرة}}}} وحتى تاريخه، "
			 "{{ويتقاضى|وتتقاضى}} راتباً شهرياً إجمالياً قدره ({{إجمالي الراتب}}) ريال سعودي، {{إجمالي الراتب كتابة}}، وتفصيله كالتالي:\n\n{{تفاصيل الراتب}}\n\n"
			 "وقد أُعطيت {{له|لها}} هذه الشهادة بناءً على {{طلبه|طلبها}} لتقديمها إلى {{الجهة المقدمة لها}}، دون أدنى مسؤولية على الشركة.",
	 "closing": "وتفضلوا بقبول فائق الاحترام والتقدير."},
	{"template_name": "تعريف بدون راتب", "subject": "شهادة تعريف", "addressee": "إلى من يهمه الأمر",
	 "body": f"تفيد {{{{الشركة}}}} بأن {_WHO}، {{{{يعمل|تعمل}}}} لدينا بوظيفة ({{{{المسمى الوظيفي}}}}) منذ تاريخ {{{{تاريخ المباشرة}}}} وحتى تاريخه.\n\n" + _GIVEN,
	 "closing": "وتفضلوا بقبول فائق الاحترام والتقدير."},
	{"template_name": "تحويل راتب", "subject": "خطاب تحويل راتب", "addressee": "السادة / {{البنك}}   المحترمين",
	 "body": "السلام عليكم ورحمة الله وبركاته، وبعد:\n\n"
			 f"نفيدكم بأن {_WHO}، {{{{يعمل|تعمل}}}} لدينا بوظيفة ({{{{المسمى الوظيفي}}}}) منذ تاريخ {{{{تاريخ المباشرة}}}}، {{{{ويتقاضى|وتتقاضى}}}} راتباً شهرياً إجمالياً قدره ({{{{إجمالي الراتب}}}}) ريال سعودي، {{{{إجمالي الراتب كتابة}}}}.\n\n"
			 "ونتعهد بتحويل راتب {{الموظف|الموظفة}} الشهري إلى {{حسابه|حسابها}} لديكم رقم الآيبان ({{الآيبان}})، وعدم تحويله إلى بنك آخر إلا بعد إخلاء طرف من بنككم. "
			 "وفي حال انتهاء {{خدماته|خدماتها}} لدينا لأي سبب، نتعهد بإشعاركم وتحويل {{مستحقاته|مستحقاتها}} النهائية إلى الحساب المذكور.",
	 "closing": "وتفضلوا بقبول فائق الاحترام والتقدير."},
	{"template_name": "عدم ممانعة", "subject": "خطاب عدم ممانعة", "addressee": "إلى من يهمه الأمر",
	 "body": f"تفيد {{{{الشركة}}}} بأن {_WHO}، {{{{يعمل|تعمل}}}} لدينا بوظيفة ({{{{المسمى الوظيفي}}}}) منذ تاريخ {{{{تاريخ المباشرة}}}} وحتى تاريخه، "
			 "ولا مانع لدى الشركة من {{الغرض}}.\n\n" + _GIVEN.replace("هذه الشهادة", "هذا الخطاب"),
	 "closing": "وتفضلوا بقبول فائق الاحترام والتقدير."},
	{"template_name": "لفت نظر", "subject": "لفت نظر", "addressee": _TO_EMP, "acknowledgement": 1,
	 "body": _HELLO + "لوحظ عليك بتاريخ {{تاريخ المخالفة}} ما يلي: {{المخالفة}}.\n\n"
			 "وحيث إن ذلك يخالف لائحة تنظيم العمل في الشركة، فإننا نلفت نظرك إلى ضرورة الالتزام وعدم تكرار ذلك، "
			 "وفي حال التكرار سيتم اتخاذ الإجراء النظامي وفق لائحة الجزاءات المعتمدة.",
	 "closing": "والله الموفق."},
	{"template_name": "إنذار", "subject": "إنذار كتابي", "addressee": _TO_EMP, "acknowledgement": 1,
	 "body": _HELLO + "نظراً لما بدر منك بتاريخ {{تاريخ المخالفة}}، وهو: {{المخالفة}}، وهو ما يخالف لائحة تنظيم العمل في الشركة، "
			 "فإننا نوجه إليك هذا الإنذار {{درجة الإنذار}}، ونطلب منك الالتزام التام بأنظمة العمل.\n\n"
			 "وفي حال تكرار المخالفة سيتم تطبيق الجزاء المنصوص عليه في لائحة الجزاءات المعتمدة ونظام العمل.",
	 "closing": "والله الموفق."},
	{"template_name": "قبول استقالة", "subject": "قبول استقالة", "addressee": _TO_EMP,
	 "body": _HELLO + "إشارة إلى الاستقالة المقدمة منك بتاريخ {{تاريخ الاستقالة}}، نفيدك بقبولها، على أن يكون آخر يوم عمل لك هو {{آخر يوم عمل}}.\n\n"
			 "وسيتم صرف مستحقاتك النهائية وفق نظام العمل بعد استكمال إجراءات إخلاء الطرف وتسليم العهد.\n\n"
			 "شاكرين لك ما قدمته خلال فترة عملك معنا.",
	 "closing": "مع تمنياتنا لك بالتوفيق."},
]
