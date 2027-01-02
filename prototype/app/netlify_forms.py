"""Check that the site's forms are wired the way Netlify Forms needs (`netlify-forms-v1`).

Netlify reads each form's fields from the HTML when the site is deployed, and from then on
stores only those fields when someone sends that form. None of the mistakes below shows an
error on the page; each one quietly loses what a visitor typed:

  * a form posted to a static page without `data-netlify="true"` (or `netlify`): Netlify
    doesn't know it, so the post goes nowhere;
  * a Netlify form with no `name`, or sent with GET (the browser's default): not captured;
  * a hidden `form-name` field that doesn't match the form's name: the post is filed under
    another form, or none;
  * a `netlify-honeypot` that names no field (or a `required` one): the spam trap catches
    nobody, or catches every real visitor;
  * a field with no `name`: the browser never sends it;
  * two different fields with one name (checkbox and radio groups excepted): one is lost;
  * a file field without `enctype="multipart/form-data"`: only the file's name arrives;
    a `multiple` file field: Netlify takes one file per field;
  * the same form name on two pages with different fields: one list of fields for both;
  * a page script that adds a field Netlify never saw in the HTML (sets `.name`, calls
    `setAttribute('name', ...)`, writes `name=` into HTML, or appends a new name to a
    `FormData`): that field is dropped.

`app.site_check static` runs these checks on every page (CI runs it). Offline: it never
contacts Netlify.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser

from app import html_attrs

RULE = "netlify-forms-v1"
NETLIFY_OWN = {"form-name"}  # Netlify's routing field, not a field of the form
NOT_SENT = {"submit", "button", "reset", "image"}
GROUPED = {"checkbox", "radio"}


@dataclass
class Field:
    tag: str
    type: str
    name: str
    multiple: bool = False
    required: bool = False


@dataclass
class Form:
    name: str
    method: str
    enctype: str
    action: str
    is_netlify: bool
    honeypot: str | None
    fields: list[Field] = field(default_factory=list)
    unnamed: list[str] = field(default_factory=list)
    form_name_values: list[str] = field(default_factory=list)

    def field_names(self) -> list[str]:
        out: list[str] = []
        for f in self.fields:
            if f.name not in out and f.name not in NETLIFY_OWN:
                out.append(f.name)
        return out


class _FormParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms: list[Form] = []
        self.inline_scripts: list[str] = []
        self._form: Form | None = None
        self._script: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        a = html_attrs.first_copy(attrs)  # `attr-once-v1`: a browser keeps the first copy
        if tag == "script" and not a.get("src"):
            self._script = []
        elif tag == "form":
            honeypot = a.get("netlify-honeypot", a.get("data-netlify-honeypot"))
            self._form = Form(
                name=a.get("name", "").strip(),
                method=(a.get("method") or "get").strip().lower(),
                enctype=(a.get("enctype") or "application/x-www-form-urlencoded").strip().lower(),
                action=a.get("action", "").strip(),
                is_netlify="netlify" in a or a.get("data-netlify", "").strip().lower() == "true",
                honeypot=honeypot.strip() if honeypot is not None else None)
            self.forms.append(self._form)
        elif self._form is not None and tag in ("input", "select", "textarea"):
            kind = (a.get("type") or ("text" if tag == "input" else tag)).strip().lower()
            if tag == "input" and kind in NOT_SENT:
                return
            name = a.get("name", "").strip()
            if not name:
                self._form.unnamed.append(f"<{tag}{' type=' + kind if tag == 'input' else ''}>")
                return
            self._form.fields.append(Field(tag, kind, name, "multiple" in a, "required" in a))
            if name == "form-name":
                self._form.form_name_values.append(a.get("value", "").strip())

    def handle_data(self, data):
        if self._script is not None:
            self._script.append(data)

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None
        elif tag == "script" and self._script is not None:
            text = "".join(self._script)
            if text.strip():
                self.inline_scripts.append(text)
            self._script = None


def parse_forms(html: str) -> list[Form]:
    p = _FormParser()
    p.feed(html)
    return p.forms


def inline_scripts(html: str) -> list[str]:
    p = _FormParser()
    p.feed(html)
    return p.inline_scripts


def _is_local_post(form: Form) -> bool:
    action = form.action.lower()
    return form.method == "post" and not re.match(r"[a-z][a-z0-9+.-]*:|//", action)


def form_problems(form: Form) -> list[str]:
    """What's wrong with one form, in plain words (empty when it's fine or not Netlify's)."""
    label = f"form {form.name!r}" if form.name else "a form"
    if not form.is_netlify:
        if _is_local_post(form):
            return [(f"{label} posts to this site but is not a Netlify form (add data-netlify=\"true\"); "
                     "a static site has nothing to receive it, so every post is lost")]
        return []
    out = []
    if not form.name:
        out.append("a Netlify form has no name, so Netlify can't file what it receives")
    if form.method != "post":
        out.append(f"{label} must be sent with POST (method=\"POST\"); Netlify ignores "
                   f"{form.method.upper()}, the browser's default")
    for value in form.form_name_values:
        if value != form.name:
            out.append(f"{label}: hidden form-name is {value!r}, so posts are filed under "
                       "another form (or none)")
    by_name: dict[str, list[Field]] = {}
    for f in form.fields:
        by_name.setdefault(f.name, []).append(f)
    if form.honeypot is not None:
        trap = by_name.get(form.honeypot)
        if not trap:
            out.append(f"{label}: honeypot field {form.honeypot!r} isn't in the form, so the spam "
                       "trap catches nobody")
        elif any(f.required for f in trap):
            out.append(f"{label}: honeypot field {form.honeypot!r} is required, so every real "
                       "visitor would fill it and be dropped as spam")
    for what in form.unnamed:
        out.append(f"{label}: a field {what} has no name, so the browser never sends it")
    for name, group in by_name.items():
        if name in NETLIFY_OWN or len(group) < 2:
            continue
        if all(f.type in GROUPED and f.type == group[0].type for f in group):
            continue
        out.append(f"{label}: the name {name!r} is used twice, so one of those fields is lost")
    for f in form.fields:
        if f.type == "file":
            if form.enctype != "multipart/form-data":
                out.append(f"{label}: file field {f.name!r} needs enctype=\"multipart/form-data\" "
                           "on the form, or only the file's name is sent")
            if f.multiple:
                out.append(f"{label}: file field {f.name!r} allows several files; Netlify takes "
                           "one file per field, so use one field per file")
    return out


_NAME_SET = [
    (re.compile(r"\.name\s*=(?!=)"), "sets a field's name"),
    (re.compile(r"""setAttribute\(\s*['"]name['"]"""), "sets a name attribute"),
    (re.compile(r"""(?:innerHTML|outerHTML|insertAdjacentHTML)[^;\n]*\bname\s*=""", re.IGNORECASE),
     "writes HTML with a name= attribute"),
]
_FD_ADD = re.compile(r"""\.(?:append|set)\(\s*(['"])([^'"]+)\1""")


def script_problems(where: str, text: str, known_fields: set[str]) -> list[str]:
    """A page script that adds form fields at run time: Netlify never saw them, so drops them."""
    out = []
    for pattern, what in _NAME_SET:
        if pattern.search(text):
            out.append(f"{where} {what} at run time; Netlify only keeps fields it saw in the "
                       "HTML when the site was deployed, so put the field in the page instead")
    if "FormData" in text:
        for _, name in _FD_ADD.findall(text):
            if name not in known_fields and name not in NETLIFY_OWN:
                out.append(f"{where} adds {name!r} to the form data, a field the page's HTML "
                           "doesn't have; Netlify drops it")
    return out
