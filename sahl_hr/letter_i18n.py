"""Letters in the employee's language.

A letter is issued in Arabic; a template may also carry a translation into
English, Urdu, Bengali or Filipino. The translation is printed under the
Arabic text, for the employee to understand what they sign, and the Arabic
text prevails.

The translated text uses the same {{placeholders}} as the Arabic one; the
values that are Arabic words (job title, nationality, ID type, service
period...) are given here in each language. Job titles come from the list
below, overridden by the one HR keeps in Sahl HR Settings."""

from __future__ import annotations

import json
import re

import frappe
from frappe.utils import add_days, flt, getdate

LANGS = {
	"en": {"label": "الإنجليزية", "native": "English", "dir": "ltr"},
	"ur": {"label": "الأردية", "native": "اردو", "dir": "rtl"},
	"bn": {"label": "البنغالية", "native": "বাংলা", "dir": "ltr"},
	"tl": {"label": "الفلبينية", "native": "Filipino", "dir": "ltr"},
}
ORDER = ("en", "ur", "bn", "tl")

# Words printed around the translation, per language.
LABELS = {
	"en": {"title": "Translation (English)", "note": "This translation is for the employee's information. In case of any difference, the Arabic text prevails.",
		   "ack": "Employee acknowledgement", "name": "Name", "sign": "Signature", "date": "Date",
		   "iqama": "Iqama", "national_id": "National ID", "id": "ID", "present": "present", "and": " and ",
		   "units": (("year", "years"), ("month", "months"), ("day", "days")),
		   "salary": {"الراتب الأساسي": "Basic salary", "بدل السكن": "Housing allowance", "بدل النقل": "Transport allowance", "بدلات أخرى": "Other allowances"}, "sar": "SAR"},
	"ur": {"title": "ترجمہ (اردو)", "note": "یہ ترجمہ ملازم کی معلومات کے لیے ہے۔ کسی بھی فرق کی صورت میں عربی متن معتبر ہوگا۔",
		   "ack": "ملازم کی جانب سے وصولی کی تصدیق", "name": "نام", "sign": "دستخط", "date": "تاریخ",
		   "iqama": "اقامہ", "national_id": "قومی شناختی کارڈ", "id": "شناختی کارڈ", "present": "اب", "and": " اور ",
		   "units": (("سال", "سال"), ("مہینہ", "مہینے"), ("دن", "دن")),
		   "salary": {"الراتب الأساسي": "بنیادی تنخواہ", "بدل السكن": "رہائش الاؤنس", "بدل النقل": "ٹرانسپورٹ الاؤنس", "بدلات أخرى": "دیگر الاؤنسز"}, "sar": "ریال"},
	"bn": {"title": "অনুবাদ (বাংলা)", "note": "এই অনুবাদটি কর্মীর অবগতির জন্য। কোনো পার্থক্য থাকলে আরবি পাঠই চূড়ান্ত বলে গণ্য হবে।",
		   "ack": "কর্মীর প্রাপ্তি স্বীকার", "name": "নাম", "sign": "স্বাক্ষর", "date": "তারিখ",
		   "iqama": "ইকামা", "national_id": "জাতীয় পরিচয়পত্র", "id": "পরিচয়পত্র", "present": "বর্তমান", "and": " ও ",
		   "units": (("বছর", "বছর"), ("মাস", "মাস"), ("দিন", "দিন")),
		   "salary": {"الراتب الأساسي": "মূল বেতন", "بدل السكن": "বাসস্থান ভাতা", "بدل النقل": "যাতায়াত ভাতা", "بدلات أخرى": "অন্যান্য ভাতা"}, "sar": "রিয়াল"},
	"tl": {"title": "Salin (Filipino)", "note": "Ang salin na ito ay para sa kaalaman ng empleyado. Kung may pagkakaiba, ang tekstong Arabic ang masusunod.",
		   "ack": "Pagkilala ng empleyado", "name": "Pangalan", "sign": "Lagda", "date": "Petsa",
		   "iqama": "Iqama", "national_id": "National ID", "id": "ID", "present": "kasalukuyan", "and": " at ",
		   "units": (("taon", "taon"), ("buwan", "buwan"), ("araw", "araw")),
		   "salary": {"الراتب الأساسي": "Batayang sahod", "بدل السكن": "Allowance sa pabahay", "بدل النقل": "Allowance sa transportasyon", "بدلات أخرى": "Iba pang allowance"}, "sar": "SAR"},
}

# Nationality -> the language a letter is translated into by default (none for Arabic speakers).
NATIONALITY_LANG = {"باكستان": "ur", "بنجلادش": "bn", "بنغلادش": "bn", "الفلبين": "tl"}
ARAB = {"السعودية", "مصر", "اليمن", "فلسطين", "السودان", "الاردن", "سوريا", "لبنان", "تونس", "الصومال", "العراق", "المغرب", "الجزائر", "ليبيا", "موريتانيا", "الكويت", "الامارات", "البحرين", "قطر", "عمان", "جيبوتي", "جزر القمر"}

# Nationality (as stored on the employee) -> en, ur, bn, tl
COUNTRIES = {
	"السعودية": ("Saudi Arabia", "سعودی عرب", "সৌদি আরব", "Saudi Arabia"),
	"لبنان": ("Lebanon", "لبنان", "লেবানন", "Lebanon"),
	"السودان": ("Sudan", "سوڈان", "সুদান", "Sudan"),
	"فلسطين": ("Palestine", "فلسطین", "ফিলিস্তিন", "Palestine"),
	"اليمن": ("Yemen", "یمن", "ইয়েমেন", "Yemen"),
	"كندا": ("Canada", "کینیڈا", "কানাডা", "Canada"),
	"مصر": ("Egypt", "مصر", "মিশর", "Egypt"),
	"اريتيريا": ("Eritrea", "اریٹیریا", "ইরিত্রিয়া", "Eritrea"),
	"الهند": ("India", "بھارت", "ভারত", "India"),
	"الفلبين": ("Philippines", "فلپائن", "ফিলিপাইন", "Pilipinas"),
	"سوريا": ("Syria", "شام", "সিরিয়া", "Syria"),
	"بنجلادش": ("Bangladesh", "بنگلہ دیش", "বাংলাদেশ", "Bangladesh"),
	"بنغلادش": ("Bangladesh", "بنگلہ دیش", "বাংলাদেশ", "Bangladesh"),
	"الاردن": ("Jordan", "اردن", "জর্ডান", "Jordan"),
	"الصومال": ("Somalia", "صومالیہ", "সোমালিয়া", "Somalia"),
	"باكستان": ("Pakistan", "پاکستان", "পাকিস্তান", "Pakistan"),
	"تشاد": ("Chad", "چاڈ", "চাদ", "Chad"),
	"نيبال": ("Nepal", "نیپال", "নেপাল", "Nepal"),
	"سري لانكا": ("Sri Lanka", "سری لنکا", "শ্রীলঙ্কা", "Sri Lanka"),
	"اثيوبيا": ("Ethiopia", "ایتھوپیا", "ইথিওপিয়া", "Ethiopia"),
	"كينية": ("Kenya", "کینیا", "কেনিয়া", "Kenya"),
	"تونس": ("Tunisia", "تیونس", "তিউনিসিয়া", "Tunisia"),
	"نيجيريا": ("Nigeria", "نائجیریا", "নাইজেরিয়া", "Nigeria"),
}

# Job title -> en, ur, bn, tl. Looked up after normalizing spaces and letter forms (see _norm).
DESIGNATIONS = {
	"مندوب مبيعات": ("Sales Representative", "سیلز ریپریزنٹیٹو", "বিক্রয় প্রতিনিধি", "Sales Representative"),
	"عامل تركيبات": ("Installation Worker", "انسٹالیشن ورکر", "ইনস্টলেশন কর্মী", "Manggagawa sa Pag-install"),
	"سائق تركيبات": ("Installation Driver", "انسٹالیشن ڈرائیور", "ইনস্টলেশন গাড়িচালক", "Drayber sa Pag-install"),
	"خطاط": ("Calligrapher", "خطاط", "ক্যালিগ্রাফার", "Kaligrapo"),
	"حداد": ("Blacksmith", "لوہار", "কামার", "Panday-bakal"),
	"عامل حداد": ("Blacksmith Worker", "لوہار ورکر", "কামার শ্রমিক", "Manggagawang Panday-bakal"),
	"فني حداد": ("Blacksmith Technician", "لوہار ٹیکنیشن", "কামার টেকনিশিয়ান", "Teknisyang Panday-bakal"),
	"عامل": ("Worker", "ورکر", "শ্রমিক", "Manggagawa"),
	"عامل ورشة": ("Workshop Worker", "ورکشاپ ورکر", "ওয়ার্কশপ শ্রমিক", "Manggagawa sa Workshop"),
	"مشرف عمال": ("Labor Supervisor", "لیبر سپروائزر", "শ্রমিক সুপারভাইজার", "Superbisor ng mga Manggagawa"),
	"مشرف عمال المطار": ("Airport Labor Supervisor", "ایئرپورٹ لیبر سپروائزر", "বিমানবন্দর শ্রমিক সুপারভাইজার", "Superbisor ng mga Manggagawa sa Paliparan"),
	"عامل حروف": ("Sign Letters Worker", "سائن لیٹرز ورکر", "সাইন লেটার শ্রমিক", "Manggagawa sa Sign Letters"),
	"عامل احرف": ("Sign Letters Worker", "سائن لیٹرز ورکر", "সাইন লেটার শ্রমিক", "Manggagawa sa Sign Letters"),
	"فني احرف": ("Sign Letters Technician", "سائن لیٹرز ٹیکنیشن", "সাইন লেটার টেকনিশিয়ান", "Teknisyan sa Sign Letters"),
	"خدمة عملاء": ("Customer Service", "کسٹمر سروس", "গ্রাহক সেবা", "Customer Service"),
	"دهان": ("Painter", "پینٹر", "রংমিস্ত্রি", "Pintor"),
	"عامل دهان": ("Painter", "پینٹر", "রংমিস্ত্রি", "Pintor"),
	"فني دهان": ("Painting Technician", "پینٹنگ ٹیکنیشن", "রং টেকনিশিয়ান", "Teknisyan sa Pagpinta"),
	"اخصائي تسويق": ("Marketing Specialist", "مارکیٹنگ اسپیشلسٹ", "মার্কেটিং বিশেষজ্ঞ", "Marketing Specialist"),
	"عامل المنيوم": ("Aluminum Worker", "ایلومینیم ورکر", "অ্যালুমিনিয়াম শ্রমিক", "Manggagawa sa Aluminyo"),
	"فني المنيوم": ("Aluminum Technician", "ایلومینیم ٹیکنیشن", "অ্যালুমিনিয়াম টেকনিশিয়ান", "Teknisyan sa Aluminyo"),
	"مشرف ورشة المنيوم": ("Aluminum Workshop Supervisor", "ایلومینیم ورکشاپ سپروائزر", "অ্যালুমিনিয়াম ওয়ার্কশপ সুপারভাইজার", "Superbisor ng Aluminum Workshop"),
	"عامل طباعة": ("Printing Worker", "پرنٹنگ ورکر", "প্রিন্টিং শ্রমিক", "Manggagawa sa Pag-iimprenta"),
	"مدير الطباعة": ("Printing Manager", "پرنٹنگ مینیجر", "প্রিন্টিং ম্যানেজার", "Printing Manager"),
	"مساعد اداري": ("Administrative Assistant", "ایڈمنسٹریٹو اسسٹنٹ", "প্রশাসনিক সহকারী", "Administrative Assistant"),
	"مصمم": ("Designer", "ڈیزائنر", "ডিজাইনার", "Designer"),
	"تصميم": ("Designer", "ڈیزائنر", "ডিজাইনার", "Designer"),
	"كهربائي": ("Electrician", "الیکٹریشن", "ইলেকট্রিশিয়ান", "Elektrisyan"),
	"عامل صيانة كهربائية": ("Electrical Maintenance Worker", "الیکٹریکل مینٹیننس ورکر", "বৈদ্যুতিক রক্ষণাবেক্ষণ শ্রমিক", "Manggagawa sa Electrical Maintenance"),
	"فني صيانة كهربائية": ("Electrical Maintenance Technician", "الیکٹریکل مینٹیننس ٹیکنیشن", "বৈদ্যুতিক রক্ষণাবেক্ষণ টেকনিশিয়ান", "Teknisyan sa Electrical Maintenance"),
	"خط انتاج": ("Production Line Worker", "پروڈکشن لائن ورکر", "প্রোডাকশন লাইন শ্রমিক", "Manggagawa sa Production Line"),
	"مشرف انتاج": ("Production Supervisor", "پروڈکشن سپروائزر", "প্রোডাকশন সুপারভাইজার", "Production Supervisor"),
	"مدير الانتاج": ("Production Manager", "پروڈکشن مینیجر", "প্রোডাকশন ম্যানেজার", "Production Manager"),
	"عامل بلاستيك": ("Plastics Worker", "پلاسٹک ورکر", "প্লাস্টিক শ্রমিক", "Manggagawa sa Plastik"),
	"نجار": ("Carpenter", "بڑھئی", "কাঠমিস্ত্রি", "Karpintero"),
	"عامل منجرة": ("Carpentry Workshop Worker", "کارپینٹری ورکشاپ ورکر", "কাঠের ওয়ার্কশপ শ্রমিক", "Manggagawa sa Karpinterya"),
	"المنجرة": ("Carpentry Workshop Worker", "کارپینٹری ورکشاپ ورکر", "কাঠের ওয়ার্কশপ শ্রমিক", "Manggagawa sa Karpinterya"),
	"مهندس": ("Engineer", "انجینئر", "প্রকৌশলী", "Inhinyero"),
	"مهندس مدني": ("Civil Engineer", "سول انجینئر", "সিভিল প্রকৌশলী", "Civil Engineer"),
	"فني هندسة مدنية": ("Civil Engineering Technician", "سول انجینئرنگ ٹیکنیشن", "সিভিল ইঞ্জিনিয়ারিং টেকনিশিয়ান", "Teknisyan sa Civil Engineering"),
	"عامل لحام": ("Welder", "ویلڈر", "ওয়েল্ডার", "Manghihinang"),
	"لحام": ("Welder", "ویلڈر", "ওয়েল্ডার", "Manghihinang"),
	"محاسب": ("Accountant", "اکاؤنٹنٹ", "হিসাবরক্ষক", "Accountant"),
	"محاسبه": ("Accountant", "اکاؤنٹنٹ", "হিসাবরক্ষক", "Accountant"),
	"مدير محاسبه ماليه": ("Financial Accounting Manager", "فنانشل اکاؤنٹنگ مینیجر", "আর্থিক হিসাব ব্যবস্থাপক", "Financial Accounting Manager"),
	"ادخال بيانات محاسبيه": ("Accounting Data Entry Clerk", "اکاؤنٹنگ ڈیٹا انٹری کلرک", "হিসাব ডেটা এন্ট্রি কর্মী", "Accounting Data Entry Clerk"),
	"ادخال قيود": ("Accounting Data Entry Clerk", "اکاؤنٹنگ ڈیٹا انٹری کلرک", "হিসাব ডেটা এন্ট্রি কর্মী", "Accounting Data Entry Clerk"),
	"ارشفه محاسبيه": ("Accounting Archive Clerk", "اکاؤنٹنگ آرکائیو کلرک", "হিসাব আর্কাইভ কর্মী", "Accounting Archive Clerk"),
	"محصل مالي": ("Collector", "کلیکٹر", "অর্থ আদায়কারী", "Kolektor"),
	"مساح": ("Surveyor", "سرویئر", "জরিপকারী", "Surveyor"),
	"فني الجلفنه": ("Galvanizing Technician", "گیلوانائزنگ ٹیکنیشن", "গ্যালভানাইজিং টেকনিশিয়ান", "Teknisyan sa Galvanizing"),
	"مشرف الجلفنه": ("Galvanizing Supervisor", "گیلوانائزنگ سپروائزر", "গ্যালভানাইজিং সুপারভাইজার", "Superbisor sa Galvanizing"),
	"عامل تطعيج": ("Metal Bending Worker", "میٹل بینڈنگ ورکر", "ধাতু বাঁকানোর শ্রমিক", "Manggagawa sa Pagbaluktot ng Metal"),
	"فني مكينه تطعيج": ("Bending Machine Technician", "بینڈنگ مشین ٹیکنیشن", "বেন্ডিং মেশিন টেকনিশিয়ান", "Teknisyan ng Bending Machine"),
	"فني مكينه وترجيت": ("Waterjet Machine Technician", "واٹر جیٹ مشین ٹیکنیشن", "ওয়াটারজেট মেশিন টেকনিশিয়ান", "Teknisyan ng Waterjet Machine"),
	"فني مكينه بلازما": ("Plasma Machine Technician", "پلازما مشین ٹیکنیشن", "প্লাজমা মেশিন টেকনিশিয়ান", "Teknisyan ng Plasma Machine"),
	"عامل مكينه": ("Machine Operator", "مشین آپریٹر", "মেশিন অপারেটর", "Machine Operator"),
	"ميكانيكي": ("Mechanic", "مکینک", "মেকানিক", "Mekaniko"),
	"عامل ميكانيكي": ("Mechanic", "مکینک", "মেকানিক", "Mekaniko"),
	"عامل مكيانيكي": ("Mechanic", "مکینک", "মেকানিক", "Mekaniko"),
	"cladding": ("Cladding Worker", "کلیڈنگ ورکر", "ক্ল্যাডিং শ্রমিক", "Manggagawa sa Cladding"),
	"عامل كلادينج": ("Cladding Worker", "کلیڈنگ ورکر", "ক্ল্যাডিং শ্রমিক", "Manggagawa sa Cladding"),
	"مشرف عمال كلادينج": ("Cladding Supervisor", "کلیڈنگ سپروائزر", "ক্ল্যাডিং সুপারভাইজার", "Superbisor sa Cladding"),
	"اخصائي شؤون موظفين": ("HR Specialist", "ایچ آر اسپیشلسٹ", "মানবসম্পদ বিশেষজ্ঞ", "HR Specialist"),
	"شؤون موظفين": ("HR Officer", "ایچ آر آفیسر", "মানবসম্পদ কর্মকর্তা", "HR Officer"),
	"مدير شؤون موظفين": ("HR Manager", "ایچ آر مینیجر", "মানবসম্পদ ব্যবস্থাপক", "HR Manager"),
	"مديره شؤون موظفين": ("HR Manager", "ایچ آر مینیجر", "মানবসম্পদ ব্যবস্থাপক", "HR Manager"),
	"ارشفه ملفات شؤون موظفين": ("HR Records Clerk", "ایچ آر ریکارڈز کلرک", "মানবসম্পদ নথি কর্মী", "HR Records Clerk"),
	"مسؤول حضور و انصراف": ("Attendance Officer", "حاضری آفیسر", "হাজিরা কর্মকর্তা", "Attendance Officer"),
	"مسؤول سيارات": ("Fleet Officer", "فلیٹ آفیسر", "গাড়ি ব্যবস্থাপনা কর্মকর্তা", "Fleet Officer"),
	"مسؤول اوامر عمل": ("Work Orders Officer", "ورک آرڈرز آفیسر", "কাজের আদেশ কর্মকর্তা", "Work Orders Officer"),
	"سائق": ("Driver", "ڈرائیور", "গাড়িচালক", "Drayber"),
	"سائق ونش": ("Crane Driver", "کرین ڈرائیور", "ক্রেন চালক", "Drayber ng Crane"),
	"سائق مستودع": ("Warehouse Driver", "گودام ڈرائیور", "গুদাম গাড়িচালক", "Drayber ng Bodega"),
	"عامل مستودع": ("Warehouse Worker", "گودام ورکر", "গুদাম শ্রমিক", "Manggagawa sa Bodega"),
	"مدير المستودع": ("Warehouse Manager", "گودام مینیجر", "গুদাম ব্যবস্থাপক", "Warehouse Manager"),
	"امن و سلامه": ("Security and Safety Officer", "سیکیورٹی اینڈ سیفٹی آفیسر", "নিরাপত্তা কর্মকর্তা", "Security and Safety Officer"),
	"حارس السكن": ("Accommodation Guard", "رہائش گاہ گارڈ", "আবাসন প্রহরী", "Guwardiya ng Tirahan"),
	"حارس المصنع": ("Factory Guard", "فیکٹری گارڈ", "কারখানা প্রহরী", "Guwardiya ng Pabrika"),
	"عامل نظافه": ("Cleaner", "صفائی ورکر", "পরিচ্ছন্নতা কর্মী", "Tagalinis"),
	"it": ("IT Specialist", "آئی ٹی اسپیشلسٹ", "আইটি বিশেষজ্ঞ", "IT Specialist"),
	"مدير عام": ("General Manager", "جنرل مینیجر", "মহাব্যবস্থাপক", "General Manager"),
	"معقب": ("Government Transactions Clerk", "سرکاری امور کلرک", "সরকারি কাজের প্রতিনিধি", "Government Transactions Clerk"),
	"علاقات حكوميه": ("Government Relations Officer", "سرکاری تعلقات آفیسر", "সরকারি সম্পর্ক কর্মকর্তা", "Government Relations Officer"),
	"سكرتير": ("Secretary", "سیکرٹری", "সচিব", "Sekretarya"),
	"محاميه": ("Lawyer", "وکیل", "আইনজীবী", "Abogado"),
	"محامي": ("Lawyer", "وکیل", "আইনজীবী", "Abogado"),
	"اخصائي نظم معلومات جغرافيه": ("GIS Specialist", "جی آئی ایس اسپیشلسٹ", "জিআইএস বিশেষজ্ঞ", "GIS Specialist"),
	"محلل نظم معلومات جغرافيه": ("GIS Analyst", "جی آئی ایس اینالسٹ", "জিআইএস বিশ্লেষক", "GIS Analyst"),
}


def _norm(s):
	"""One spelling for lookups: spaces, alef forms, taa marbuta, case."""
	s = re.sub(r"\s+", " ", str(s or "")).strip().lower()
	s = re.sub("[أإآ]", "ا", s).replace("ة", "ه").replace("ى", "ي")
	return s


_BUILTIN = {_norm(k): v for k, v in DESIGNATIONS.items()}


def builtin_designation(title):
	t = _BUILTIN.get(_norm(title))
	return dict(zip(ORDER, t)) if t else {}


def saved_designations():
	return frappe.parse_json(frappe.db.get_single_value("Sahl HR Settings", "designation_translations") or "{}") or {}


def designation(title, lang):
	if not title:
		return ""
	saved = {_norm(k): v for k, v in saved_designations().items()}
	return ((saved.get(_norm(title)) or {}).get(lang) or builtin_designation(title).get(lang) or "").strip()


def company_names_en():
	return frappe.parse_json(frappe.db.get_single_value("Sahl HR Settings", "letter_company_names_en") or "{}") or {}


def default_lang(nationality, available):
	if not nationality or nationality in ARAB:
		return ""
	lang = NATIONALITY_LANG.get(nationality, "en")
	return lang if lang in available else "en" if "en" in available else ""


def _period(start, end, lang):
	from dateutil.relativedelta import relativedelta

	d = relativedelta(getdate(add_days(end, 1)), getdate(start))
	L = LABELS[lang]
	parts = [f"{n} {one if n == 1 else many}" for n, (one, many) in zip((d.years, d.months, d.days), L["units"]) if n]
	if len(parts) < 2:
		return "".join(parts)
	comma = "، " if lang == "ur" else ", "
	return comma.join(parts[:-1]) + L["and"] + parts[-1]


def values(v, e, lang, left, day):
	"""The employee's values for the translated text: words in the language,
	the rest (name, numbers, dates, what the user typed) as in Arabic."""
	L = LABELS[lang]
	i = ORDER.index(lang)
	out = dict(v)
	out["المسمى الوظيفي"] = designation(e.designation, lang) or v.get("المسمى الوظيفي", "")
	nat = e.get("custom_nationality") or ""
	out["الجنسية"] = COUNTRIES[nat][i] if nat in COUNTRIES else nat
	id_type = e.get("custom_id_type")
	out["نوع الهوية"] = L["national_id"] if id_type == "National ID" else L["iqama"] if id_type == "Iqama" else L["id"]
	if not left:
		out["تاريخ نهاية الخدمة"] = L["present"]
	if e.date_of_joining:
		out["مدة الخدمة"] = _period(e.date_of_joining, e.relieving_date if left else day, lang)
	en_name = (company_names_en().get(e.company) or "").strip()
	if en_name:
		out["الشركة"] = en_name
	if v.get("إجمالي الراتب"):
		from frappe.utils import money_in_words

		total = flt(str(v["إجمالي الراتب"]).replace(",", ""))
		out["إجمالي الراتب كتابة"] = money_in_words(total, "SAR").rstrip(".") if lang == "en" else ""
		out["تفاصيل الراتب"] = "\n".join(
			f"- {L['salary'][k]}: {v[k]} {L['sar']}" for k in L["salary"] if v.get(k) and flt(str(v[k]).replace(",", "")))
	return out


def template_translations(doc):
	try:
		t = json.loads(doc.get("translations") or "{}") or {}
	except ValueError:
		t = {}
	return {k: t[k] for k in ORDER if isinstance(t.get(k), dict) and (t[k].get("body") or "").strip()}


def clean(translations):
	"""Translations from the template editor: known languages with a body only."""
	out = {}
	for k in ORDER:
		t = (translations or {}).get(k) or {}
		if (t.get("body") or "").strip():
			out[k] = {f: (t.get(f) or "").strip() for f in ("subject", "addressee", "body", "closing")}
	return out


def info():
	return {k: {**LANGS[k], **{x: LABELS[k][x] for x in ("title", "note", "ack", "name", "sign", "date")}} for k in ORDER}


# ------------------------------------------------------------------ standard translations
# Same placeholders as the Arabic templates in letters.DEFAULTS; {{a|b}} is the man|woman form.

_WHO = {
	"en": "{{Mr.|Ms.}} {{الاسم}}, nationality: {{الجنسية}}, holder of {{نوع الهوية}} No. ({{رقم الهوية}})",
}
_GIVEN_EN = "This certificate has been issued at {{his|her}} request, without any liability on the company towards third parties."
_TO_EMP = {
	"en": "{{Mr.|Ms.}} {{الاسم}}\nEmployee No.: {{الرقم الوظيفي}}",
	"ur": "{{جناب|محترمہ}} {{الاسم}}\nملازم نمبر: {{الرقم الوظيفي}}",
	"bn": "{{জনাব|জনাবা}} {{الاسم}}\nকর্মী নম্বর: {{الرقم الوظيفي}}",
	"tl": "{{G.|Gng.}} {{الاسم}}\nNumero ng Empleyado: {{الرقم الوظيفي}}",
}
_HELLO = {"en": "Dear {{Sir|Madam}},\n\n", "ur": "السلام علیکم،\n\n", "bn": "আসসালামু আলাইকুম,\n\n", "tl": "Magandang araw,\n\n"}

TEMPLATES = {
	"شهادة خبرة": {
		"en": {"subject": "Experience Certificate", "addressee": "To Whom It May Concern",
			   "body": f"This is to certify that {_WHO['en']}, worked with {{{{الشركة}}}} as ({{{{المسمى الوظيفي}}}}) from {{{{تاريخ المباشرة}}}} to {{{{تاريخ نهاية الخدمة}}}}, for a total service period of {{{{مدة الخدمة}}}}.\n\n"
					   "During {{his|her}} service with us, {{he|she}} was an example of diligence, honesty and good conduct.\n\n" + _GIVEN_EN,
			   "closing": "We wish {{him|her}} every success."},
	},
	"تعريف بالراتب": {
		"en": {"subject": "Salary Certificate", "addressee": "To Whom It May Concern",
			   "body": f"This is to certify that {_WHO['en']}, has been working with {{{{الشركة}}}} as ({{{{المسمى الوظيفي}}}}) since {{{{تاريخ المباشرة}}}} to date, "
					   "and receives a total monthly salary of ({{إجمالي الراتب}}) Saudi Riyals ({{إجمالي الراتب كتابة}}), as follows:\n\n{{تفاصيل الراتب}}\n\n"
					   "This certificate has been issued at {{his|her}} request, to be submitted to {{الجهة المقدمة لها}}, without any liability on the company.",
			   "closing": "Yours faithfully."},
	},
	"تعريف بدون راتب": {
		"en": {"subject": "Employment Certificate", "addressee": "To Whom It May Concern",
			   "body": f"This is to certify that {_WHO['en']}, has been working with {{{{الشركة}}}} as ({{{{المسمى الوظيفي}}}}) since {{{{تاريخ المباشرة}}}} to date.\n\n" + _GIVEN_EN,
			   "closing": "Yours faithfully."},
	},
	"تحويل راتب": {
		"en": {"subject": "Salary Transfer Letter", "addressee": "To: {{البنك}}",
			   "body": "Dear Sirs,\n\n"
					   f"We would like to inform you that {_WHO['en']}, has been working with us as ({{{{المسمى الوظيفي}}}}) since {{{{تاريخ المباشرة}}}}, and receives a total monthly salary of ({{{{إجمالي الراتب}}}}) Saudi Riyals ({{{{إجمالي الراتب كتابة}}}}).\n\n"
					   "We undertake to transfer {{his|her}} monthly salary to {{his|her}} account with you, IBAN ({{الآيبان}}), and not to transfer it to another bank without a clearance letter from your bank. "
					   "Should {{his|her}} service with us end for any reason, we undertake to notify you and to transfer {{his|her}} final dues to the said account.",
			   "closing": "Yours faithfully."},
	},
	"عدم ممانعة": {
		"en": {"subject": "No Objection Letter", "addressee": "To Whom It May Concern",
			   "body": f"This is to certify that {_WHO['en']}, has been working with {{{{الشركة}}}} as ({{{{المسمى الوظيفي}}}}) since {{{{تاريخ المباشرة}}}} to date, "
					   "and the company has no objection to {{الغرض}}.\n\n" + _GIVEN_EN.replace("This certificate", "This letter"),
			   "closing": "Yours faithfully."},
	},
	"لفت نظر": {
		"en": {"subject": "Notice", "addressee": _TO_EMP["en"],
			   "body": _HELLO["en"] + "It was noted on {{تاريخ المخالفة}} that: {{المخالفة}}.\n\n"
					   "As this violates the company's work regulations, we draw your attention to the need to comply and not to repeat it. "
					   "If it is repeated, the statutory action will be taken in accordance with the approved disciplinary regulations.",
			   "closing": "Best regards."},
		"ur": {"subject": "توجہ دہانی نوٹس", "addressee": _TO_EMP["ur"],
			   "body": _HELLO["ur"] + "مورخہ {{تاريخ المخالفة}} کو آپ کے بارے میں درج ذیل بات نوٹ کی گئی: {{المخالفة}}۔\n\n"
					   "چونکہ یہ کمپنی کے ورک ریگولیشنز کی خلاف ورزی ہے، اس لیے ہم آپ کی توجہ دلاتے ہیں کہ آپ ان کی پابندی کریں اور اسے دوبارہ نہ دہرائیں۔ "
					   "دوبارہ ایسا ہونے کی صورت میں منظور شدہ تادیبی ضوابط کے مطابق قانونی کارروائی کی جائے گی۔",
			   "closing": "نیک خواہشات کے ساتھ۔"},
		"bn": {"subject": "দৃষ্টি আকর্ষণ নোটিশ", "addressee": _TO_EMP["bn"],
			   "body": _HELLO["bn"] + "{{تاريخ المخالفة}} তারিখে আপনার ক্ষেত্রে নিম্নলিখিত বিষয়টি লক্ষ্য করা গেছে: {{المخالفة}}।\n\n"
					   "যেহেতু এটি কোম্পানির কর্ম নিয়মাবলীর লঙ্ঘন, তাই আমরা আপনার দৃষ্টি আকর্ষণ করছি যে আপনাকে নিয়ম মেনে চলতে হবে এবং এর পুনরাবৃত্তি করা যাবে না। "
					   "পুনরাবৃত্তি হলে অনুমোদিত শাস্তিমূলক বিধিমালা অনুযায়ী আইনগত ব্যবস্থা নেওয়া হবে।",
			   "closing": "শুভেচ্ছান্তে।"},
		"tl": {"subject": "Paunawa", "addressee": _TO_EMP["tl"],
			   "body": _HELLO["tl"] + "Napansin noong {{تاريخ المخالفة}} ang sumusunod: {{المخالفة}}.\n\n"
					   "Dahil ito ay labag sa mga regulasyon sa trabaho ng kumpanya, ipinapaalala namin sa iyo na kailangan mong sumunod at huwag na itong ulitin. "
					   "Kung mauulit ito, gagawin ang naaayong aksyon alinsunod sa aprubadong mga patakaran sa disiplina.",
			   "closing": "Lubos na gumagalang."},
	},
	"إنذار": {
		"en": {"subject": "Written Warning", "addressee": _TO_EMP["en"],
			   "body": _HELLO["en"] + "Due to what you did on {{تاريخ المخالفة}}, namely: {{المخالفة}}, which violates the company's work regulations, "
					   "we hereby issue you this {{درجة الإنذار}} warning and require you to fully comply with the work rules.\n\n"
					   "If the violation is repeated, the penalty stipulated in the approved disciplinary regulations and the Labor Law will be applied.",
			   "closing": "Best regards."},
		"ur": {"subject": "تحریری وارننگ", "addressee": _TO_EMP["ur"],
			   "body": _HELLO["ur"] + "مورخہ {{تاريخ المخالفة}} کو آپ سے سرزد ہونے والی خلاف ورزی، یعنی: {{المخالفة}}، جو کمپنی کے ورک ریگولیشنز کے خلاف ہے، "
					   "کی بنا پر ہم آپ کو یہ {{درجة الإنذار}} وارننگ جاری کرتے ہیں اور آپ سے کام کے قوانین کی مکمل پابندی کا مطالبہ کرتے ہیں۔\n\n"
					   "خلاف ورزی دہرانے کی صورت میں منظور شدہ تادیبی ضوابط اور لیبر لاء میں درج سزا نافذ کی جائے گی۔",
			   "closing": "نیک خواہشات کے ساتھ۔"},
		"bn": {"subject": "লিখিত সতর্কবার্তা", "addressee": _TO_EMP["bn"],
			   "body": _HELLO["bn"] + "{{تاريخ المخالفة}} তারিখে আপনার দ্বারা সংঘটিত বিষয়, অর্থাৎ: {{المخالفة}}, যা কোম্পানির কর্ম নিয়মাবলীর লঙ্ঘন, "
					   "সেজন্য আমরা আপনাকে এই {{درجة الإنذار}} সতর্কবার্তা প্রদান করছি এবং কাজের নিয়মাবলী সম্পূর্ণভাবে মেনে চলার নির্দেশ দিচ্ছি।\n\n"
					   "লঙ্ঘনের পুনরাবৃত্তি হলে অনুমোদিত শাস্তিমূলক বিধিমালা ও শ্রম আইনে বর্ণিত শাস্তি প্রয়োগ করা হবে।",
			   "closing": "শুভেচ্ছান্তে।"},
		"tl": {"subject": "Nakasulat na Babala", "addressee": _TO_EMP["tl"],
			   "body": _HELLO["tl"] + "Dahil sa iyong ginawa noong {{تاريخ المخالفة}}, na: {{المخالفة}}, na labag sa mga regulasyon sa trabaho ng kumpanya, "
					   "binibigyan ka namin ng {{درجة الإنذار}} babalang ito at hinihiling namin na ganap kang sumunod sa mga patakaran sa trabaho.\n\n"
					   "Kung mauulit ang paglabag, ipapataw ang parusang nakasaad sa aprubadong mga patakaran sa disiplina at sa Labor Law.",
			   "closing": "Lubos na gumagalang."},
	},
	"قبول استقالة": {
		"en": {"subject": "Acceptance of Resignation", "addressee": _TO_EMP["en"],
			   "body": _HELLO["en"] + "With reference to the resignation you submitted on {{تاريخ الاستقالة}}, we inform you that it has been accepted, and your last working day will be {{آخر يوم عمل}}.\n\n"
					   "Your final dues will be paid in accordance with the Labor Law after completing the clearance procedures and handing over the company property in your custody.\n\n"
					   "Thank you for your contributions during your employment with us.",
			   "closing": "We wish you every success."},
		"ur": {"subject": "استعفیٰ کی منظوری", "addressee": _TO_EMP["ur"],
			   "body": _HELLO["ur"] + "مورخہ {{تاريخ الاستقالة}} کو آپ کی طرف سے جمع کرائے گئے استعفیٰ کے حوالے سے آپ کو مطلع کیا جاتا ہے کہ اسے منظور کر لیا گیا ہے، اور آپ کا آخری کام کا دن {{آخر يوم عمل}} ہوگا۔\n\n"
					   "کلیئرنس کا عمل مکمل کرنے اور کمپنی کی امانتیں حوالے کرنے کے بعد آپ کے حتمی واجبات لیبر لاء کے مطابق ادا کیے جائیں گے۔\n\n"
					   "ہمارے ساتھ کام کے دوران آپ کی خدمات کا شکریہ۔",
			   "closing": "آپ کے لیے نیک خواہشات کے ساتھ۔"},
		"bn": {"subject": "পদত্যাগপত্র গ্রহণ", "addressee": _TO_EMP["bn"],
			   "body": _HELLO["bn"] + "{{تاريخ الاستقالة}} তারিখে আপনার জমা দেওয়া পদত্যাগপত্রের প্রেক্ষিতে জানানো যাচ্ছে যে তা গৃহীত হয়েছে, এবং আপনার শেষ কর্মদিবস হবে {{آخر يوم عمل}}।\n\n"
					   "ছাড়পত্রের প্রক্রিয়া সম্পন্ন করা এবং আপনার দায়িত্বে থাকা কোম্পানির সম্পদ হস্তান্তরের পর শ্রম আইন অনুযায়ী আপনার চূড়ান্ত পাওনা পরিশোধ করা হবে।\n\n"
					   "আমাদের সাথে কাজের সময় আপনার অবদানের জন্য ধন্যবাদ।",
			   "closing": "আপনার সাফল্য কামনা করি।"},
		"tl": {"subject": "Pagtanggap ng Pagbibitiw", "addressee": _TO_EMP["tl"],
			   "body": _HELLO["tl"] + "Kaugnay ng pagbibitiw na iyong isinumite noong {{تاريخ الاستقالة}}, ipinapaalam namin sa iyo na ito ay tinanggap na, at ang iyong huling araw ng trabaho ay {{آخر يوم عمل}}.\n\n"
					   "Ang iyong huling sahod at mga benepisyo ay babayaran alinsunod sa Labor Law matapos makumpleto ang clearance at maibalik ang mga ari-arian ng kumpanya na nasa iyong pangangalaga.\n\n"
					   "Salamat sa iyong mga naiambag habang nagtatrabaho ka sa amin.",
			   "closing": "Hangad namin ang iyong tagumpay."},
	},
}


# The certificates in Urdu, Bengali and Filipino (the salary in words is given in English only).
_WHO_UR = "{{جناب|محترمہ}} {{الاسم}}، قومیت: {{الجنسية}}، {{نوع الهوية}} نمبر ({{رقم الهوية}}) کے حامل"
_WHO_BN = "{{জনাব|জনাবা}} {{الاسم}}, জাতীয়তা: {{الجنسية}}, {{نوع الهوية}} নম্বর ({{رقم الهوية}})-এর অধিকারী"
_WHO_TL = "si {{G.|Gng.}} {{الاسم}}, nasyonalidad: {{الجنسية}}, may hawak ng {{نوع الهوية}} Blg. ({{رقم الهوية}})"
_GIVEN_UR = "یہ سرٹیفکیٹ ان کی درخواست پر جاری کیا گیا ہے، اور اس سے کمپنی پر کسی تیسرے فریق کے حوالے سے کوئی ذمہ داری عائد نہیں ہوتی۔"
_GIVEN_BN = "এই সনদটি তার অনুরোধে প্রদান করা হলো, এতে তৃতীয় পক্ষের প্রতি কোম্পানির কোনো দায়বদ্ধতা নেই।"
_GIVEN_TL = "Ibinigay ang sertipikong ito sa kanyang kahilingan, nang walang anumang pananagutan ng kumpanya sa ibang partido."
_CONCERN = {"ur": "متعلقہ حکام کے نام", "bn": "সংশ্লিষ্ট সকলের প্রতি", "tl": "Sa Kinauukulan"}
_FAITH = {"ur": "احترام کے ساتھ۔", "bn": "বিনীত।", "tl": "Lubos na gumagalang."}
_WORKING = {
	"ur": "{{تاريخ المباشرة}} سے اب تک ہمارے ہاں ({{المسمى الوظيفي}}) کے عہدے پر کام کر {{رہے|رہی}} ہیں",
	"bn": "{{تاريخ المباشرة}} থেকে অদ্যাবধি {{الشركة}}-তে ({{المسمى الوظيفي}}) পদে কর্মরত আছেন",
	"tl": "ay nagtatrabaho sa {{الشركة}} bilang ({{المسمى الوظيفي}}) mula {{تاريخ المباشرة}} hanggang sa kasalukuyan",
}

_MORE = {
	"شهادة خبرة": {
		"ur": {"subject": "تجربے کا سرٹیفکیٹ", "addressee": _CONCERN["ur"],
			   "body": f"{{{{الشركة}}}} تصدیق کرتی ہے کہ {_WHO_UR}، نے ہمارے ہاں ({{{{المسمى الوظيفي}}}}) کے عہدے پر {{{{تاريخ المباشرة}}}} سے {{{{تاريخ نهاية الخدمة}}}} تک کام کیا، اور ان کی کل مدت ملازمت {{{{مدة الخدمة}}}} ہے۔\n\n"
					   "ہمارے ہاں ملازمت کے دوران وہ محنت، دیانتداری اور اچھے اخلاق کی ایک مثال {{رہے|رہیں}}۔\n\n" + _GIVEN_UR,
			   "closing": "ہم ان کی کامیابی کے لیے نیک خواہشات کا اظہار کرتے ہیں۔"},
		"bn": {"subject": "অভিজ্ঞতা সনদ", "addressee": _CONCERN["bn"],
			   "body": f"এই মর্মে প্রত্যয়ন করা যাচ্ছে যে, {_WHO_BN}, {{{{الشركة}}}}-তে ({{{{المسمى الوظيفي}}}}) পদে {{{{تاريخ المباشرة}}}} থেকে {{{{تاريخ نهاية الخدمة}}}} পর্যন্ত কাজ করেছেন, মোট চাকরির মেয়াদ {{{{مدة الخدمة}}}}।\n\n"
					   "আমাদের এখানে কর্মরত থাকাকালীন তিনি পরিশ্রম, সততা ও সদাচরণের দৃষ্টান্ত ছিলেন।\n\n" + _GIVEN_BN,
			   "closing": "আমরা তার সার্বিক সাফল্য কামনা করি।"},
		"tl": {"subject": "Sertipiko ng Karanasan", "addressee": _CONCERN["tl"],
			   "body": f"Ito ay nagpapatunay na {_WHO_TL}, ay nagtrabaho sa {{{{الشركة}}}} bilang ({{{{المسمى الوظيفي}}}}) mula {{{{تاريخ المباشرة}}}} hanggang {{{{تاريخ نهاية الخدمة}}}}, sa kabuuang panahon ng serbisyo na {{{{مدة الخدمة}}}}.\n\n"
					   "Sa panahon ng kanyang serbisyo sa amin, siya ay naging halimbawa ng sipag, katapatan at mabuting asal.\n\n" + _GIVEN_TL,
			   "closing": "Hangad namin ang kanyang tagumpay."},
	},
	"تعريف بالراتب": {
		"ur": {"subject": "تنخواہ کا سرٹیفکیٹ", "addressee": _CONCERN["ur"],
			   "body": f"{{{{الشركة}}}} تصدیق کرتی ہے کہ {_WHO_UR}، {_WORKING['ur']}، اور ان کی کل ماہانہ تنخواہ ({{{{إجمالي الراتب}}}}) سعودی ریال ہے، جس کی تفصیل درج ذیل ہے:\n\n{{{{تفاصيل الراتب}}}}\n\n"
					   "یہ سرٹیفکیٹ ان کی درخواست پر {{الجهة المقدمة لها}} کو پیش کرنے کے لیے جاری کیا گیا ہے، اور اس سے کمپنی پر کوئی ذمہ داری عائد نہیں ہوتی۔",
			   "closing": _FAITH["ur"]},
		"bn": {"subject": "বেতন সনদ", "addressee": _CONCERN["bn"],
			   "body": f"এই মর্মে প্রত্যয়ন করা যাচ্ছে যে, {_WHO_BN}, {_WORKING['bn']} এবং মাসিক মোট ({{{{إجمالي الراتب}}}}) সৌদি রিয়াল বেতন পান, যার বিবরণ নিম্নরূপ:\n\n{{{{تفاصيل الراتب}}}}\n\n"
					   "এই সনদটি তার অনুরোধে {{الجهة المقدمة لها}}-এর নিকট দাখিলের জন্য প্রদান করা হলো, এতে কোম্পানির কোনো দায়বদ্ধতা নেই।",
			   "closing": _FAITH["bn"]},
		"tl": {"subject": "Sertipiko ng Sahod", "addressee": _CONCERN["tl"],
			   "body": f"Ito ay nagpapatunay na {_WHO_TL}, {_WORKING['tl']}, at tumatanggap ng kabuuang buwanang sahod na ({{{{إجمالي الراتب}}}}) Saudi Riyals, na binubuo ng:\n\n{{{{تفاصيل الراتب}}}}\n\n"
					   "Ibinigay ang sertipikong ito sa kanyang kahilingan upang isumite sa {{الجهة المقدمة لها}}, nang walang anumang pananagutan ng kumpanya.",
			   "closing": _FAITH["tl"]},
	},
	"تعريف بدون راتب": {
		"ur": {"subject": "ملازمت کا سرٹیفکیٹ", "addressee": _CONCERN["ur"],
			   "body": f"{{{{الشركة}}}} تصدیق کرتی ہے کہ {_WHO_UR}، {_WORKING['ur']}۔\n\n" + _GIVEN_UR, "closing": _FAITH["ur"]},
		"bn": {"subject": "চাকরি সনদ", "addressee": _CONCERN["bn"],
			   "body": f"এই মর্মে প্রত্যয়ন করা যাচ্ছে যে, {_WHO_BN}, {_WORKING['bn']}।\n\n" + _GIVEN_BN, "closing": _FAITH["bn"]},
		"tl": {"subject": "Sertipiko ng Pagtatrabaho", "addressee": _CONCERN["tl"],
			   "body": f"Ito ay nagpapatunay na {_WHO_TL}, {_WORKING['tl']}.\n\n" + _GIVEN_TL, "closing": _FAITH["tl"]},
	},
	"تحويل راتب": {
		"ur": {"subject": "تنخواہ کی منتقلی کا خط", "addressee": "بخدمت: {{البنك}}",
			   "body": f"محترم حضرات،\n\nہم آپ کو مطلع کرتے ہیں کہ {_WHO_UR}، {{{{تاريخ المباشرة}}}} سے ہمارے ہاں ({{{{المسمى الوظيفي}}}}) کے عہدے پر کام کر {{{{رہے|رہی}}}} ہیں، اور ان کی کل ماہانہ تنخواہ ({{{{إجمالي الراتب}}}}) سعودی ریال ہے۔\n\n"
					   "ہم ذمہ لیتے ہیں کہ ان کی ماہانہ تنخواہ آپ کے بینک میں ان کے اکاؤنٹ، آئی بین ({{الآيبان}})، میں منتقل کریں گے، اور آپ کے بینک سے کلیئرنس لیٹر کے بغیر کسی دوسرے بینک میں منتقل نہیں کریں گے۔ "
					   "کسی بھی وجہ سے ان کی ملازمت ختم ہونے کی صورت میں ہم آپ کو مطلع کریں گے اور ان کے حتمی واجبات مذکورہ اکاؤنٹ میں منتقل کریں گے۔",
			   "closing": _FAITH["ur"]},
		"bn": {"subject": "বেতন স্থানান্তর পত্র", "addressee": "বরাবর: {{البنك}}",
			   "body": f"জনাব,\n\nআমরা আপনাদের জানাচ্ছি যে, {_WHO_BN}, {{{{تاريخ المباشرة}}}} থেকে আমাদের এখানে ({{{{المسمى الوظيفي}}}}) পদে কর্মরত আছেন এবং মাসিক মোট ({{{{إجمالي الراتب}}}}) সৌদি রিয়াল বেতন পান।\n\n"
					   "আমরা অঙ্গীকার করছি যে, তার মাসিক বেতন আপনাদের ব্যাংকে তার হিসাবে, আইবান ({{الآيبان}}), স্থানান্তর করব এবং আপনাদের ব্যাংকের ছাড়পত্র ছাড়া অন্য কোনো ব্যাংকে স্থানান্তর করব না। "
					   "কোনো কারণে আমাদের এখানে তার চাকরি শেষ হলে আমরা আপনাদের অবহিত করব এবং তার চূড়ান্ত পাওনা উক্ত হিসাবে স্থানান্তর করব।",
			   "closing": _FAITH["bn"]},
		"tl": {"subject": "Liham ng Paglilipat ng Sahod", "addressee": "Para sa: {{البنك}}",
			   "body": f"Mga Ginoo,\n\nIpinapaalam namin sa inyo na {_WHO_TL}, ay nagtatrabaho sa amin bilang ({{{{المسمى الوظيفي}}}}) mula {{{{تاريخ المباشرة}}}}, at tumatanggap ng kabuuang buwanang sahod na ({{{{إجمالي الراتب}}}}) Saudi Riyals.\n\n"
					   "Nangangako kami na ililipat ang kanyang buwanang sahod sa kanyang account sa inyong bangko, IBAN ({{الآيبان}}), at hindi ito ililipat sa ibang bangko nang walang clearance letter mula sa inyong bangko. "
					   "Kung matapos ang kanyang serbisyo sa amin sa anumang dahilan, nangangako kaming ipaalam sa inyo at ilipat ang kanyang huling sahod at mga benepisyo sa nasabing account.",
			   "closing": _FAITH["tl"]},
	},
	"عدم ممانعة": {
		"ur": {"subject": "عدم اعتراض کا خط", "addressee": _CONCERN["ur"],
			   "body": f"{{{{الشركة}}}} تصدیق کرتی ہے کہ {_WHO_UR}، {_WORKING['ur']}، اور کمپنی کو {{{{الغرض}}}} پر کوئی اعتراض نہیں ہے۔\n\n" + _GIVEN_UR.replace("یہ سرٹیفکیٹ", "یہ خط"),
			   "closing": _FAITH["ur"]},
		"bn": {"subject": "অনাপত্তি পত্র", "addressee": _CONCERN["bn"],
			   "body": f"এই মর্মে প্রত্যয়ন করা যাচ্ছে যে, {_WHO_BN}, {_WORKING['bn']} এবং {{{{الغرض}}}} বিষয়ে কোম্পানির কোনো আপত্তি নেই।\n\n" + _GIVEN_BN.replace("এই সনদটি", "এই পত্রটি"),
			   "closing": _FAITH["bn"]},
		"tl": {"subject": "Liham ng Walang Pagtutol", "addressee": _CONCERN["tl"],
			   "body": f"Ito ay nagpapatunay na {_WHO_TL}, {_WORKING['tl']}, at walang pagtutol ang kumpanya sa {{{{الغرض}}}}.\n\n" + _GIVEN_TL.replace("ang sertipikong ito", "ang liham na ito"),
			   "closing": _FAITH["tl"]},
	},
}
for _name, _tr in _MORE.items():
	TEMPLATES[_name].update(_tr)


def seed_translations():
	"""Give the standard templates the languages they lack; a language a template already has is kept as it is."""
	for name, tr in TEMPLATES.items():
		if not frappe.db.exists("Sahl Letter Template", name):
			continue
		doc = frappe._dict(translations=frappe.db.get_value("Sahl Letter Template", name, "translations"))
		have = template_translations(doc)
		missing = {k: v for k, v in tr.items() if k not in have}
		if missing:
			frappe.db.set_value("Sahl Letter Template", name, "translations",
								json.dumps({**have, **missing}, ensure_ascii=False), update_modified=False)
