"""`aria-v1` to `aria-v28`: every ARIA attribute and role on a page read against the WAI-ARIA 1.2 tables.

    python -m app.aria_check page.html [more.html ...]

A screen reader only obeys ARIA it recognises. `aria-labeledby` (one "l"), `role="buton"`,
`aria-expanded="yes"` or `aria-pressed` on a plain link look fine in the source, pass an HTML
validator, and are silently ignored, so the label, the role or the state never reaches the
person listening. This reads each one against the tables axe-core uses (`app.aria_tables`,
generated from axe-core 4.14.1 by `tests/make_aria_tables.py`):

  * every `aria-*` attribute is a real one (a near miss gets a hint) and not a deprecated one
    (`aria-grabbed`, `aria-dropeffect`);
  * its value fits its type: `true`/`false`, one of the listed words, a whole number at or
    above its minimum, a number, an id that exists on the page; written exactly, in lowercase
    and with no spaces around it (axe-core refuses `"true "`, and `aria-current="Page"`);
    an empty value only where ARIA allows one;
  * `role` holds exactly one role, which is real, not abstract (`widget`, `section`, ...) and
    not deprecated (`directory`, `doc-endnote`, ...);
  * a role's required states are there (`role="checkbox"` needs `aria-checked`, `heading`
    needs `aria-level` unless it's an `<h1>`-`<h6>`), with axe-core's three exceptions: a
    separator nobody can focus, a combobox marked closed, a slider with `aria-valuetext`;
  * a role's prohibited attributes aren't used (`role="presentation" aria-label`), and an
    element with no role that may not be named (`<div>`, `<span>`, `<p>`, a link with no
    `href`, an unknown tag) has no `aria-label`/`aria-labelledby`;
  * every attribute is one the element's role supports (its role, or the role its HTML gives
    it): `aria-pressed` belongs on a button, `aria-checked` on a checkbox, and an element with
    no role at all takes only the global ones.

`aria-v1` is stricter than axe-core on purpose in four places (each one an attribute a
screen reader would ignore anyway): a value with a capital letter (`aria-hidden="True"`), an
id list where only some ids exist, a role followed by fallback roles, and `aria-label` on a
`<div>` that also has text (axe-core asks a person to look; this fails it).
`tests/aria_axe.json` records axe-core's own answers for thousands of snippets, and the tests
prove nothing this passes is refused by axe-core.

`aria-v2` reads roles that only make sense together (axe-core's `aria-required-parent` and
`aria-required-children`, ported):

  * a role that must sit inside another does (`tab` in `tablist`, `listitem` in `list`,
    `option` in `listbox`, `cell` in `row`, ...), looking up through elements with no role
    (a plain `<div>`), "none"/"presentation" and `group` where the role allows one, and
    through `aria-owns` pointing at it or anything around it;
  * a role that must hold items (`tablist`, `list`, `menu`, `tree`, `grid`, `table`, `row`,
    `feed`, ...) holds at least one, looking down through plain elements and hidden ones not
    counted, and holds nothing else a screen reader would count (a link in a `tablist`, an
    `aria-label`led `<span>` in a `list`), unless that thing's own role belongs there; with
    `aria-busy="true"` an empty one passes while a script fills it.

`aria-v2` is stricter than axe-core on purpose in two places: an empty `list`/`tablist`/`menu`
(axe-core asks a person to look; this fails it unless `aria-busy="true"`), and elements
hidden from screen readers (axe-core skips them; this reads them, since they show up broken
the moment a script reveals them). `tests/aria_tree_axe.json` records axe-core's answers for
thousands of small trees; nothing this passes is refused by axe-core.

`aria-v3` reads numbers that must agree with each other, which axe-core doesn't check at all:

  * on an element whose role is `slider`, `scrollbar`, `progressbar`, `meter`, a focusable
    `separator` or `spinbutton`, `aria-valuemax` isn't below `aria-valuemin`, and
    `aria-valuenow` lies between them. A missing bound is the one Chromium uses (0 and 100;
    a spinbutton's range stays open on any side the page doesn't set). Out of range,
    Chromium quietly hands screen readers the nearest end instead (a fan "at 50 of 10" is
    read as 10), so the page says one number and the listener hears another;
  * `aria-posinset` isn't past the end of its `aria-setsize` ("item 7 of 3"), unless the size
    is `-1` (not known).

Native `<input>`, `<progress>` and `<meter>` are left out: the browser reads their own `min`,
`max` and `value` there. `tests/aria_range_chromium.json` records what Chromium hands a screen
reader for thousands of ranges; the tests prove this fails exactly the ones whose number
Chromium changes or whose range is backwards.

`aria-v4` reads a table's, grid's or treegrid's row and column numbers against its own counts,
which axe-core doesn't check either (ARIA 1.2: `aria-rowcount`/`aria-colcount` are the full
table's size, `-1` when it isn't known; `aria-rowindex`/`aria-colindex` an item's place in it):

  * `aria-rowcount` isn't smaller than the rows already on the page (rows hidden from screen
    readers aren't counted), and no row's cells cover more columns than `aria-colcount`
    (a `<td>`/`<th>`'s own `colspan`, else `aria-colspan`);
  * no `aria-rowindex` is past `aria-rowcount`, and no `aria-colindex` (with its span) past
    `aria-colcount`;
  * row numbers go up down the table, and column numbers go up across each row.

Rows are found looking down from the table through elements with no role, `rowgroup` and
`group`; a table inside a cell keeps its own rows. Since `aria-v7`, rows and cells moved by
`aria-owns` are followed (see below).

`aria-v5` adds what a re-read of WAI-ARIA 1.2 (W3C Recommendation, 6 June 2023) showed `aria-v4`
missed:

  * on a `<td>`/`<th>`, browsers "MUST ignore" `aria-colspan`/`aria-rowspan` and use the HTML
    `colspan`/`rowspan`, so spans are read that way (`aria-v4` had it the other way round), and
    an ARIA span that says something different from the HTML one is named;
  * a cell's `aria-rowindex` is the same as its row's (a cell starts in the row that holds it);
  * `aria-colindex` on a row (1.2 allows it, meaning the row's cells sit in columns from there
    on): not past `aria-colcount`, its cells not running past it, no cell numbered before it,
    and no cell in that row spanning more than one row or column (the spec allows the row
    form only then).

`aria-v6` closes two gaps `aria-v4`/`aria-v5` left:

  * in a native `<table>`, a cell with `rowspan` takes up columns in the rows below it, within
    its row group (`<thead>`, `<tbody>`, `<tfoot>`, or a run of `<tr>` straight in the table),
    the way HTML's table model places cells. A row's width now counts those columns too, so a
    row that only looks narrow enough because a cell from above is holding part of it fails
    against `aria-colcount` like any other too-wide row. `tests/table_rows_chromium.json`
    records how many columns Chromium lays each row out across, for hundreds of tables; the
    tests prove the count here matches it on every row;
  * no cell's `aria-colindex` is left of where it sits: the cells before it in its row (with
    their spans) already reach some column, and Chromium (`ui/accessibility/ax_table_info.cc`)
    then hands screen readers the next column instead of the written one. `aria-v4` only
    compared numbered cells with each other, so `<td>a</td><td aria-colindex="1">` and a
    number inside an earlier cell's `colspan` both slipped through.

`aria-v7` follows `aria-owns` in tables, the way Chromium builds its accessibility tree
(recorded in `tests/aria_owns_chromium.json`): an element another one owns leaves its place in
the page and is read after the owner's own children, in `aria-owns` order. So a row or cell a
table, row group or row takes in from elsewhere counts toward that table's numbers (row count,
row and column order, a row's width), and one taken out of a table no longer counts toward
it. Before, a third row added by `aria-owns` to a table saying `aria-rowcount="2"` passed, and
a table that had given one of its rows away failed for a row it no longer has. As in
Chromium, unknown and repeated ids are skipped and an owner that isn't drawn takes nothing.
ARIA 1.2 allows each element one owner and no loops; a page that breaks that is named (an id
in two elements' `aria-owns`, an `aria-owns` listing its own element, or one taking something
that already holds it), and nothing involved is moved, because Chromium's choice there
depends on more than the page shows.

`aria-v8` makes the `aria-v2` role checks follow `aria-owns` the same way (recorded in
`tests/owned_roles_chromium.json`): a list whose items another `aria-owns` took away is empty,
an item a hidden owner lists has no list, a button taken out of a list no longer counts against
it, and an owner listing itself doesn't hold itself. Until then they followed it the way
axe-core does (added to the owner, never taken from where the page writes it). Where a page
breaks the one-owner or no-loop rule, the elements left in doubt (the contested element, its
owners, where it's written, and what's inside it) get no role message, so the rule break is the
one message. Recording it also showed `aria-v7` wrong in one place: an `aria-owns` listing an
element that holds the owner in the page is ignored by Chromium every time, even after another
`aria-owns` has moved the owner away, so it's named like an owner listing itself instead of
being called a loop (655 recorded tables now count as keeping the rules, up from 471; the same
one still differs). Called without the owner map, `parent_problem` and `children_problem` give
the old axe-core answer.

`aria-v9` names a list item, option or tree item that Chromium reads as plain text
(`ax_object.cc`: `IsOrphanedListItem`, `IsOrphanedOption`, `IsOrphanedTreeItem`; recorded in
`tests/item_context_chromium.json`). Chromium keeps `role="listitem"` only when the item's own
`aria-owns` owner is a list or group, or the page as written puts it inside one (`<ul>`, `<ol>`,
`<menu>` count), looking up only through `<div>`, `<span>`, `<slot>` and custom elements with no
`role`, and through `role="none"`/`"presentation"` (a wrapper's role is the first real word of
its `role`); `option` likewise with a listbox, group or `<select>`, and `treeitem` with a tree or
group, also through other tree items. So an item inside a `<section>`, `<p>`, `<b>` or `<label>`
in its list, or one that reaches its list only through a wrapper an `aria-owns` moved, is read as
plain text and the list doesn't count it; the item gets the role its tag gives it (a `<button>`
stays a button). This is stricter than axe-core, which looks through those tags. A list left
empty only by such items isn't told it's empty too (the item's message says why). Tabs and menu
items aren't affected (Chromium keeps them).

`aria-v11` reads two more of Chromium's role rules its own way (`ax_object.cc`; recorded in
`tests/region_names_chromium.json`). A `region` or `form` keeps its role when the page wrote a
name for the element itself: an `aria-label` holding anything but ASCII whitespace (a no-break
space is a name to Chromium), a `title` attribute at all (even `title=""`), an
`aria-labelledby` or the misspelled `aria-labeledby` naming an id on the page; or when it has
an `aria-roledescription` attribute at all. And `role="none"`/`"presentation"` gives way to the
element's own role only for focus or Chromium's list of global attributes, which leaves out
aria-hidden, aria-disabled, aria-invalid, aria-haspopup, aria-errormessage, aria-dropeffect,
aria-grabbed and aria-actions (axe-core counts them) and holds aria-labeledby. `aria-labeledby`
still fails as a misspelling, but the message no longer says screen readers ignore it.

`aria-v12` reads a `<section>` tag the same way (`ax_object.cc`: a `kSection` becomes `kRegion`
only when `IsNameFromAuthorAttribute()`; recorded in `tests/section_names_chromium.json`): it
is a region when the page wrote it a name by the `aria-v11` rule, and otherwise no landmark. An
`aria-roledescription` doesn't make a `<section>` a region (it keeps only a written
`role="region"`). Until 0.5.310 a `<section>` took axe-core's rule: a blank `title`, a label of
Unicode spaces and `aria-labeledby` didn't name it, and an `aria-labelledby` naming only ids
that aren't on the page did. A `<form>` tag keeps axe-core's rule (a form landmark only with a
name): Chromium's own tree calls every `<form>` a form, but its source leaves named and unnamed
forms to each platform's accessibility layer, which this checker can't see.

`aria-v13` reads the items of a role that needs them (`list`, `tablist`, `menu`, `listbox`,
`tree`, ...) the way Chromium counts them (`ui/accessibility/ax_tree.cc`:
`RecursivelyPopulateOrderedSetItemsMap` walks down through every node
`IsIgnoredContainerForOrderedSet()`, which holds every `kGenericContainer`; recorded in
`tests/wrapper_attrs_chromium.json`). An element with no role that Chromium calls `generic` (a
`<div>`, `<span>`, `<b>`, an unnamed `<section>`, a link with no `href`, a custom element, ...;
`_GENERIC_TAGS`) is looked through even when it has one of axe-core's global ARIA attributes or
can take focus, so the items inside it count. Until 0.5.310 such a wrapper was a child "with no
role" (axe-core's rule), and a list holding one got a false "screen readers lose count of the
items". A tag Chromium gives a role of its own (`<p>`, `<em>`, `<code>`, ...) keeps axe-core's
rule: counted as a child when it has a global attribute or focus, looked through when not.

`aria-v14` looks through a `<label>` the same way. Chromium's tree calls it `LabelText`, and
`IsIgnoredContainerForOrderedSet()` holds `kLabelText` beside `kGenericContainer`, so the tabs
or menu items inside a `<label tabindex="0">` or `<label title="...">` are counted. Until 0.5.311
such a label was a child "with no role" and its set got a false "screen readers lose count of
the items"; `aria-v13`'s record had called `LabelText` a context, which the count never stops at.
A list item or option inside a `<label>` is still read as plain text (`aria-v9`: Chromium's item
check stops at a `<label>`), so its list still has nothing in it there.

`aria-v15` looks through a `<details>` the same way. This checker reads it as a `group`, and so
does the DevTools protocol, but Chromium's own raw role for it is `kDetails` (number 34 in
Chromium 159; a real `role="group"` is `kGroup`, 93), and `IsIgnoredContainerForOrderedSet()`
holds `kDetails`. So the tabs, menu items or tree items inside an open `<details>` are counted,
whatever attributes it has, and a role Chromium passes over to the tag (`role="foo"`, a
`role="region"` with no name, a `role="none"` undone by focus) keeps it a `<details>`. Until
0.5.312 such a `<details>` was a child with role "group" and its set got a false "screen readers
lose count of the items". Going up from an item (`GetOrderedSet()`, the same list) a `<details>`
is passed the same way, so a tab inside one no longer gets a false "must sit inside "tablist"";
a list item, option or tree item there still gets `aria-v9`'s "plain text" message (Chromium's
item check stops at a `<details>`). A `<details role="group">` is `kGroup` and still counts as a
child; its `<summary>` (`DisclosureTriangle`) does too. Recorded in
`tests/wrapper_attrs_chromium.json`.

`aria-v16` reads an `<li>` the way Chromium 159's tree does (recorded in
`tests/list_item_roles_chromium.json`): it stays a list item only when its parent `<ul>`, `<ol>` or
`<menu>` has no role attribute, an empty one, or one written exactly `list` or `directory`.
Otherwise (`role="menu"`, `"tablist"`, `"tree"`, `"none"` even when focus undoes it, but also
`"LIST"`, `" list"`, `"list foo"`, `" "` or `"foo"`, which Chromium still reads as a list) Chromium
marks the `<li>` ignored, whatever focus or global attributes it has, unless a role word of its own
takes over (`role="listitem"`, `"tab"`, `"generic"`, ...). axe-core keeps it a `listitem` unless
the list is `role="none"`/`"presentation"`. So `<ul role="menu"><li><a role="menuitem">` and
`<ul role="tablist"><li><button role="tab">` pass: until 0.5.313 each got two false messages
("may only hold ... items, but holds <li> (role "listitem")" and "must sit inside"). A tree item
or option in such an `<li>` still gets `aria-v9`'s "plain text" message (Chromium's item check
stops at the `<li>`). A list that is still a list but whose role isn't written exactly `list`
gets its own message (`dropped_items_problem`) in place of "announces it empty".

`aria-v17` gives that message to one more kind of list: a `<ul>`, `<ol>` or `<menu>` with
`role="none"` or `"presentation"` that focus (`tabindex`) or a global attribute (`aria-label`,
`aria-describedby`, ...; `_UNDOES_NONE`) undoes. Chromium 159 reads such a list as a list again,
but still drops its `<li>` (recorded in `tests/list_item_roles_chromium.json` and
`tests/list_rule_chromium.json`: 18 such lists, every one `list` with its `<li>` ignored), so a
screen reader announces a list with nothing in it. Until 0.5.315 nothing said so: the list was
taken to be hidden, as its author meant. The message names what undoes the role.

`aria-v18` reads `contenteditable` the way Chromium 159 does (recorded in
`tests/contenteditable_chromium.json`). An element is focusable through it only when it is an
editing host: its own attribute is bare, empty, `true` or `plaintext-only` (any letter case;
`" true"`, `"yes"`, `"inherit"` and `"false"` aren't) and its parent isn't editable. Such a host
undoes `role="none"`/`"presentation"` like `tabindex`, and a `role="separator"` that is one is
focusable (so it needs its value attributes). An `<img alt="">` whose own attribute turns editing
on stays an image even inside an editable parent. Until 0.5.317 a bare or empty
`contenteditable` counted as off (`<nav role="none" contenteditable>` was taken to be hidden,
though Chromium reads it as `navigation`) and one inside an editable parent as on.

Since `tab-stops-v1` (0.5.318) `tabindex` is read with HTML's rules for integers (`html_int`):
`"0abc"`, `"+0"` and `"1.5"` make an element focusable, as they do in Chromium 159 (recorded in
`tests/tab_stops_chromium.json`), and `"\u00a00"` doesn't.

`aria-v19` keeps an `<img alt="">` an image where Chromium 159 does (recorded in
`tests/img_roles_chromium.json`): a `title` with anything in it (one space, a tab or a newline is
enough; `title=""` isn't), or an `onclick`, `onmousedown` or `onmouseup` attribute (even empty;
`ondblclick`, `onkeydown`, `onmouseover` and `onpointerdown` don't count). Neither undoes an
explicit `role="none"`/`"presentation"`. Until 0.5.319 only a global ARIA attribute, focus or
its own `contenteditable` kept it (axe-core's rule), so `<div role="list"><img alt=""
title="Logo"></div>` was taken to hold nothing, though a screen reader finds an image there.
A click handler added from a script (`addEventListener`) can't be seen in the HTML, so it isn't.

`aria-v20` reads a label on `role="none"`/`"presentation"` the way Chromium 159 does (recorded in
`tests/none_names_chromium.json`): ARIA prohibits `aria-label` and `aria-labelledby` there, but
any such attribute undoes the `none`, the element keeps its own role and a label with text is its
name. The message says so (the role Chromium reads, the name) instead of "(screen readers ignore
it there)", which stays only for a `none` reached by passing over an unnamed `region` or `form`,
where Chromium does ignore the label. A list that `aria-v17`'s message already covers gets no
second message.

`aria-v21` says when something else undoes `role="none"`/`"presentation"` (recorded in
`tests/none_undone_chromium.json`). In Chromium 159 every attribute in `_UNDOES_NONE` does it even
when empty (`aria-label=""`, `aria-describedby=""`, `aria-live`, ...), and so does focus
(`tabindex`, `contenteditable`, or a tag that takes focus itself: a `<button>`, a link with
`href`); `aria-hidden`, `aria-disabled`, `aria-invalid`, `aria-haspopup`, `tabindex=""` and
`title=""` don't. Until 0.5.321 nothing was said, so an author took the element to be hidden while
a screen reader announced its role. The message names what undoes it and the role Chromium reads
(`<h2 role="none" tabindex="-1">`: "tabindex (it makes the element focusable) undoes role="none" in
Chromium, so it reads it as "heading""). None when Chromium then reads the element as `generic`
(nothing is announced), beside `aria-v20`'s label message or `aria-v17`'s list message, or where the
`none` sticks. A `disabled` control (or one inside a `<fieldset disabled>`, outside its first
`<legend>`) isn't focusable, even with a `tabindex`, so `role="none"` holds on it; until 0.5.321
this checker read it as focusable.

`aria-v22` reads `<p>` and `<form>` the way Chromium 159 does (recorded in
`tests/tag_roles_chromium.json`): wherever the tag decides the role, a `<p>` is a `paragraph` and a
`<form>` is a `form`, with or without a name. Until 0.5.322 `chromium_role` read both as no role
(axe-core's table, which has no `paragraph` and wants a name for `form`), so
`<p role="none" tabindex="-1">` and `<form role="none" aria-live="">` got no message though
Chromium shows them, and a label on `<p role="none">` was said to keep "this <p>" without naming
its role. axe-core's own reading (`implicit_role`) is unchanged.

`aria-v23` reads fourteen more tags the way Chromium 159 does (recorded in
`tests/more_tag_roles_chromium.json`): wherever the tag decides the role, a `<blockquote>`,
`<caption>`, `<code>`, `<mark>`, `<strong>` and `<time>` keep their own name as their role, `<del>`
and `<s>` are a `deletion`, `<ins>` an `insertion`, `<em>` an `emphasis`, `<sub>` a `subscript`,
`<sup>` a `superscript`, and `<hgroup>` and `<address>` a `group`. Until 0.5.323 `chromium_role` read
all fourteen as no role, so `<strong role="none" tabindex="-1">` got no message though Chromium
announces it, and a label on `<em role="none">` was said to keep "this <em>" without naming its
role. Tags Chromium gives only a word of its own (`Abbr`, `Figcaption`, `Legend`, ...) aren't
ARIA roles and are still read as no role.

`aria-v24` reads what the browser's own stylesheet hides the way Chromium 159 does (recorded in
`tests/ua_hidden_chromium.json`): a `<dialog>` without `open` and a `<datalist>` are hidden with
what they hold, like the `hidden` attribute; a `display` in the `style` attribute shows any of them
again (any value CSS accepts except `none` and `revert-layer`, and `revert` for the dialog and the
datalist; the last valid one wins, `!important` beats the rest); `hidden="until-found"` keeps the
element and hides only what a block-like box holds; and `display:none` counts only when it wins.
An `<option>` or `<optgroup>` in a drop-down `<select>`, or a disabled one, never takes focus, so
`tabindex` doesn't undo its `role="none"`, and a `<select>`'s `size` is read with HTML's integer
rules. Until 0.5.324 a closed dialog was read as a `dialog`, `<select><option role="none"
tabindex="-1">` was said to be undone, and `<div hidden style="display:block">` and
`hidden="until-found"` were hidden with everything inside.

`aria-v25` reads SVG drawn inside a page the way Chromium 159 does (recorded in
`tests/svg_roles_chromium.json`). An `<svg>` in the page is an image (`img`) when it holds any
element or has a name, focus or a global attribute, unless something inside it is kept (text in a
`<text>`, a link, anything named, focusable or given a role): then Chromium gives it a word of its
own (`SvgRoot`, read here as no role); an empty one is left out. Inside it, a `<g>` or another
`<svg>` is a `group`, a shape a `graphics-symbol`, a `<use>` a `graphics-object` and an `<image>`
an `img`, but only when named, focusable, holding a `<title>` or carrying a global attribute. The
`hidden` attribute and `contenteditable` are HTML's, so neither does anything on an SVG element.
Until 0.5.325 every `<svg>` without a role was read as no role, so `<svg role="none"
tabindex="-1">`, which Chromium announces as an image, got no message, and `<svg hidden>`, which
Chromium shows, was read as hidden.

`aria-v26` reads `visibility` the way Chromium 159's accessibility tree does (recorded in
`tests/visibility_ax_chromium.json`): it is inherited, so what a hidden element holds is left out
too, unless it says `visibility: visible` itself; `initial` is `visible`, the other CSS-wide words
and an invalid value take the parent's; the last valid declaration in `style` wins, `!important`
first; SVG elements read their own `visibility` attribute, HTML ignores it; and a hidden element is
looked through, so a visible list item inside one is still the list's item. Until 0.5.333
`visibility:hidden` anywhere in the element's own `style` hid it (even followed by
`visibility:visible`), and what it held was kept.

`aria-v27` reads the page's stylesheets too (recorded in Chromium 159 at a 1280 px and a 390 px
window, `tests/sheet_ax_chromium.json`): a `display` or `visibility` a `<style>` or a local
stylesheet gives an element counts like one in its `style` attribute, with CSS's order (`!important`
in `style`, then `!important` in a sheet, then `style`, then a sheet; `revert-layer` in `style` goes
back to the sheet). The rules and their `@media` are read by `a11y_check` (`apply_sheets`, which
puts each winner on the element); this file only reads what it put there, so with no sheets applied
nothing changes. The command line reads each page's sheets at both widths and marks a finding that
only one width has. Until 0.5.334 a link a sheet hid with `display: none` (a closed phone menu) was
still read as shown.

`aria-v28` reads a box `display` makes a list item the way Chromium 159 does (recorded at both
widths, `tests/list_item_box_chromium.json`): any `list-item` display (`list-item`, `inline
list-item`, `flow-root list-item`, `inherit` from an `<li>`, from `style` or a sheet) makes a
`listitem` of a `<div>`, `<span>`, `<pre>`, `<b>`, `<i>`, `<small>`, about thirty more tags and any
tag HTML doesn't know, wherever it is (no list needed), when no role word Chromium uses is written
(`box_item`). A tag with a role of its own, a word of Chromium's own, or a `generic` Chromium gives
on purpose (`<a>` with no `href`, an unnamed `<section>`) keeps it. A list, menu or list box counts
such a box as a `listitem` item. Until 0.5.335 the checker read the tag, so `<div role="list">`
holding `<div style="display:list-item">` got a false "announces it empty". Written down, not
modelled: a drawn `<template>` or `<datalist>`, and a `<p>` between a list and a box item.

Standard library only. Exit 0 when nothing failed, 1 when something did, 2 on a usage error.
"""
from __future__ import annotations

import argparse
import collections
import difflib
import re
import sys
from pathlib import Path

from app import aria_tables as T, screen

RULE = "aria-v1"
_WS = re.compile(r"[ \t\n\f\r]+")
_INT = re.compile(r"[-+]?[0-9]+\Z")
_DEC = re.compile(r"[-+]?([0-9]*)\.?([0-9]*)\Z")
_SPACE = " \t\n\f\r"
# idref attributes `a11y_check`'s reference check already follows (one finding is enough)
_REFS_ELSEWHERE = frozenset({"aria-controls", "aria-labelledby", "aria-describedby"})
_SECTIONING = frozenset({"article", "aside", "main", "nav", "section"})
_GLOBAL = frozenset(k for k, v in T.ATTRS.items() if v[3])


def _tokens(value: str | None) -> list[str]:
    return [t for t in _WS.split(value or "") if t]


def _attr(n, name: str) -> str | None:
    v = n.attrs.get(name, False)
    if v is False:
        return None
    return "" if v is None else v


def _has(n, name: str) -> bool:
    return name in n.attrs


def _ancestors(n):
    p = n.parent
    while p is not None:
        yield p
        p = p.parent


def _text(n) -> str:
    out = []
    for c in getattr(n, "children", []):
        out.append(c if isinstance(c, str) else _text(c))
    return "".join(out)


def html_int(value: str | None) -> int | None:
    """`tab-stops-v1` (0.5.318): HTML's rules for parsing integers, the way a browser reads
    `tabindex`: ASCII spaces first, then `+` or `-`, then ASCII digits; anything after the digits
    is ignored. None when there are no digits (`"abc"`, `""`, `"- 1"`). Recorded in
    `tests/tab_stops_chromium.json`: `"0abc"`, `"+0"` and `"1.5"` make a `<div>` focusable in
    Chromium 159."""
    if value is None:
        return None
    m = re.match(r"([+-]?)([0-9]+)", value.lstrip(" \t\n\f\r"))
    if not m:
        return None
    return -int(m.group(2)) if m.group(1) == "-" else int(m.group(2))


# `aria-v21`: the controls `disabled` turns off, on themselves or from a `<fieldset disabled>`
# (the same list `a11y_check._disabled` uses for Tab's stops)
_DISABLES = ("button", "input", "select", "textarea")


def _control_disabled(n) -> bool:
    """`aria-v21`: a `<button>`, `<input>`, `<select>` or `<textarea>` with `disabled` (any value),
    or inside a `<fieldset disabled>` but not inside that fieldset's first `<legend>` child.
    Chromium 159 doesn't focus it even with a `tabindex` or `contenteditable` (recorded in
    `tests/none_undone_chromium.json`), so `role="none"` holds on it."""
    if n.tag not in _DISABLES:
        return False
    if _has(n, "disabled"):
        return True
    below = n
    for a in _ancestors(n):
        if a.tag == "fieldset" and _has(a, "disabled"):
            legend = next((c for c in _elements(a) if c.tag == "legend"), None)
            if below is not legend:
                return True
        below = a
    return False


def select_listbox(n) -> bool:
    """`aria-v24`: True when `<select>` `n` draws a list box (`multiple`, or a `size` above 1 read
    with HTML's integer rules: `" 2"`, `"+2"` and `"2x"` count), False for a drop-down. Recorded in
    `tests/ua_hidden_chromium.json`; until 0.5.324 only plain digits counted, so
    `<select size=" 2">`, which Chromium 159 calls a `listbox`, was read as a `combobox`."""
    if _has(n, "multiple"):
        return True
    size = html_int(_attr(n, "size"))
    return size is not None and size > 1


def _option_unfocusable(n) -> bool:
    """`aria-v24`: True for an `<option>` or `<optgroup>` that Chromium 159 never focuses, whatever
    `tabindex` or `contenteditable` it has: one inside a drop-down `<select>` (`select_listbox` is
    False; `role="listbox"` on it changes nothing), a disabled one, or an option in a disabled
    `<optgroup>`. A disabled `<select>` or `<fieldset>` doesn't count (Chromium still focuses the
    options of a list box it disables). So `role="none"` holds there unless a global attribute
    such as `aria-live` undoes it. Recorded in `tests/ua_hidden_chromium.json`."""
    if n.tag not in ("option", "optgroup"):
        return False
    if _has(n, "disabled"):
        return True
    p = n.parent
    if n.tag == "option" and p is not None and p.tag == "optgroup" and _has(p, "disabled"):
        return True
    sel = next((a for a in _ancestors(n) if a.tag == "select"), None)
    return sel is not None and not select_listbox(sel)


def _tag_focus(n) -> bool:
    """`aria-v21`: focus the tag itself gives, with no `tabindex` or `contenteditable`: a link or
    image-map area with `href`, a control that isn't disabled, a `<summary>` or an `<iframe>`."""
    if n.tag in ("a", "area"):
        return _has(n, "href")
    if _control_disabled(n):
        return False
    if n.tag in ("button", "select", "textarea", "summary", "iframe"):
        return True
    return n.tag == "input" and (_attr(n, "type") or "").lower() != "hidden"


def _focusable(n) -> bool:
    # `tab-stops-v1`: until 0.5.318 only `\s*-?\d+\s*` counted, so `tabindex="0abc"`, `"+0"` and
    # `"1.5"` (focusable in Chromium) didn't, and `"\u00a00"` (not focusable) did
    # `aria-v21`: until 0.5.321 a disabled control counted, even though Chromium 159 doesn't focus
    # it, whatever `tabindex` or `contenteditable` it has
    if _control_disabled(n) or _option_unfocusable(n):   # aria-v24: options Chromium never focuses
        return False
    if html_int(_attr(n, "tabindex")) is not None:
        return True
    return _tag_focus(n) or _editing_host(n)


# `aria-v18`: the `contenteditable` values HTML reads as "editable" (any letter case, no spaces
# trimmed; bare or empty is "true"), recorded in `tests/contenteditable_chromium.json`
_EDITABLE_ON = ("", "true", "plaintext-only")


def _editable_own(n) -> bool | None:
    """`aria-v18`: what `n`'s own `contenteditable` says: True (bare, empty, `true` or
    `plaintext-only`, any letter case), False (`false`), or None (no attribute, or a value HTML
    doesn't know, such as `inherit`, `yes` or `" true"`: the parent decides)."""
    v = _attr(n, "contenteditable")
    if v is None:
        return None
    v = v.lower()
    return True if v in _EDITABLE_ON else False if v == "false" else None


def _editable(n) -> bool:
    """`aria-v18`: True when `n` is editable: the nearest `contenteditable` that says yes or no,
    on `n` or above it, says yes."""
    for v in (n, *_ancestors(n)):
        own = _editable_own(v)
        if own is not None:
            return own
    return False


def _editing_host(n) -> bool:
    """`aria-v18`: True when `contenteditable` makes `n` focusable in Chromium: its own attribute
    turns editing on and its parent isn't editable. Until 0.5.317 a bare or empty attribute was
    read as off (`<nav role="none" contenteditable>` kept `none`, though Chromium reads it as
    `navigation`), and one inside an editable parent as on (Chromium leaves it unfocusable)."""
    # aria-v25: `contenteditable` is HTML's; on an SVG element Chromium 159 ignores it
    return _editable_own(n) is True and (n.parent is None or not _editable(n.parent)) and not in_svg(n)


# `aria-v19`: the event attributes that keep an `<img alt="">` an image in Chromium 159 (it reads
# a mouse click handler as a sign the image does something), recorded in
# `tests/img_roles_chromium.json`
_CLICK_ATTRS = ("onclick", "onmousedown", "onmouseup")


def _img_kept(n) -> bool:
    """`aria-v19`: True when Chromium keeps an `<img alt="">` an image for a reason other than
    ARIA, focus or `contenteditable`: a non-empty `title` (whitespace counts) or a click handler
    attribute."""
    return bool(_attr(n, "title")) or any(_has(n, a) for a in _CLICK_ATTRS)


def _named(n) -> bool:
    return bool((_attr(n, "aria-label") or "").strip() or (_attr(n, "aria-labelledby") or "").strip()
                or (_attr(n, "title") or "").strip())


def implicit_role(n, ids: dict | None = None) -> str | None:
    """The role an element's HTML gives it (a port of axe-core's `implicitHtmlRoles`, simplified
    where noted: `<aside>` is always complementary, a `<th>` always a column header)."""
    t = n.tag
    fixed = {"article": "article", "aside": "complementary", "body": "document", "button": "button",
             "datalist": "listbox", "dd": "definition", "dfn": "term", "details": "group",
             "dialog": "dialog", "dt": "term", "fieldset": "group", "figure": "figure",
             "hr": "separator", "li": "listitem", "main": "main", "math": "math", "menu": "list",
             "meter": "meter", "nav": "navigation", "ol": "list", "optgroup": "group",
             "option": "option", "output": "status", "progress": "progressbar", "search": "search",
             "summary": "button", "table": "table", "tbody": "rowgroup", "textarea": "textbox",
             "tfoot": "rowgroup", "thead": "rowgroup", "tr": "row", "ul": "list", "th": "columnheader"}
    if t in fixed:
        return fixed[t]
    if t in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return "heading"
    if t in ("a", "area"):
        return "link" if _has(n, "href") else None
    if t in ("footer", "header"):
        if any(a.tag in _SECTIONING for a in _ancestors(n)):
            return None
        return "contentinfo" if t == "footer" else "banner"
    if t == "form":
        return "form" if _named(n) else None
    if t == "section":   # aria-v12: Chromium's name rule (`_chromium_named`), not axe-core's
        return "region" if _chromium_named(n) else None
    if t == "img":
        empty_alt = _has(n, "alt") and not _attr(n, "alt")
        global_aria = any(a in _GLOBAL for a in n.attrs)
        # aria-v18: its own contenteditable turning editing on keeps it an image even where it
        # isn't focusable (inside an editable parent), as Chromium 159 does
        kept = _focusable(n) or _editable_own(n) is True
        # aria-v19: so does a title with anything in it, or a click handler attribute
        kept = kept or _img_kept(n)
        return "presentation" if empty_alt and not global_aria and not kept else "img"
    if t == "select":   # aria-v24: `size` read with HTML's integer rules (`select_listbox`)
        return "listbox" if select_listbox(n) else "combobox"
    if t == "td":
        table = next((a for a in _ancestors(n) if a.tag == "table"), None)
        role = (role_pick(table) or "") if table is not None else ""   # aria-v10: the word Chromium uses
        return "gridcell" if role in ("grid", "treegrid") else "cell"
    if t == "input":
        typ = (_attr(n, "type") or "").strip().lower()
        listed = False
        lid = _attr(n, "list")
        if lid and ids is not None and lid in ids and ids[lid].tag == "datalist":
            listed = True
        if typ == "checkbox":
            return "checkbox"
        if typ == "number":
            return "spinbutton"
        if typ == "radio":
            return "radio"
        if typ == "range":
            return "slider"
        if typ == "search":
            return "combobox" if listed else "searchbox"
        if typ in ("button", "image", "reset", "submit"):
            return "button"
        if typ in ("text", "tel", "url", "email", ""):
            return "combobox" if listed else "textbox"
        return "textbox"
    return None


def _implicit_attrs(n) -> tuple[str, ...]:
    if n.tag == "input":
        typ = (_attr(n, "type") or "").strip().lower()
        return T.IMPLICIT_ATTRS.get(f"input:{typ}", T.IMPLICIT_ATTRS.get("input", ()))
    return T.IMPLICIT_ATTRS.get(n.tag, ())


def _ident(n) -> str:
    i = _attr(n, "id")
    if i:
        return f" id={i!r}"
    c = " ".join(_tokens(_attr(n, "class")))
    return f" class={c!r}" if c else ""


def _a(tag: str) -> str:
    return f"an <{tag}>" if tag[:1] in "aeiou" else f"a <{tag}>"


def _near(name: str, choices) -> str:
    m = difflib.get_close_matches(name, sorted(choices), n=1, cutoff=0.75)
    return f" (did you mean '{m[0]}'?)" if m else ""


def check_value(name: str, value: str, ids: dict | None = None) -> str | None:
    """Why `value` isn't a value `name` takes, or None when it is."""
    typ, values, allow_empty, _g, _d, minimum = T.ATTRS[name]
    if allow_empty and value.strip(_SPACE) == "":
        return None
    if typ == "string":
        return None if value.strip(_SPACE) else "is empty, which ARIA doesn't allow here"
    if typ in ("idref", "idrefs"):
        refs = _tokens(value)
        if typ == "idref" and (len(refs) != 1 or value != value.strip(_SPACE)):
            return "must be exactly one id, with no spaces around it"
        if ids is not None:
            missing = [r for r in refs if r not in ids]
            if missing:
                return f"points at an id that doesn't exist ({missing[0]!r})"
        return None
    if value == "":
        return "is empty, which ARIA doesn't allow here"
    if value != value.strip(_SPACE):
        return "has spaces around it (write it with none; axe-core reads it as a different word)"
    if typ in ("boolean", "nmtoken"):
        allowed = ("true", "false") if typ == "boolean" else values
        if value.lower() not in allowed:
            return f"isn't one of: {', '.join(allowed)}"
        if value != value.lower():
            return f"write it in lowercase ({value.lower()!r})"
        return None
    if typ == "nmtokens":
        for tok in _tokens(value):
            if tok.lower() not in values:
                return f"{tok!r} isn't one of: {', '.join(values)}"
            if tok != tok.lower():
                return f"write it in lowercase ({tok.lower()!r})"
        return None
    if typ == "int":
        if not _INT.match(value):
            return "isn't a whole number"
        if minimum is not None and int(value) < minimum:
            return f"is below its minimum of {minimum}"
        return None
    if typ == "decimal":
        m = _DEC.match(value)
        if not (m and (m.group(1) or m.group(2))):
            return "isn't a number"
        return None
    return None  # pragma: no cover - every type in the table is handled above


def check_element(n, ids: dict | None = None) -> list[str]:
    """Everything wrong with one element's ARIA, as sentences for a person."""
    out: list[str] = []
    where = f"<{n.tag}{_ident(n)}>"
    aria = [a for a in n.attrs if a.startswith("aria-")]
    known = []
    for a in aria:
        if a == "aria-labeledby":   # aria-v11: Chromium reads it as a name, so it isn't ignored there
            out.append(f"{where}: 'aria-labeledby' isn't an ARIA attribute (did you mean 'aria-labelledby'?); "
                       "Chromium reads it as aria-labelledby anyway, but it isn't in the ARIA standard, so "
                       "other browsers and checkers may not")
            continue
        if a not in T.ATTRS:
            out.append(f"{where}: '{a}' isn't an ARIA attribute{_near(a, T.ATTRS)}; screen readers ignore it")
            continue
        if T.ATTRS[a][4]:
            out.append(f"{where}: '{a}' is deprecated in ARIA 1.1 and screen readers no longer use it; drop it")
            continue
        known.append(a)
        if a in _REFS_ELSEWHERE:
            why = check_value(a, _attr(n, a) or "", None)
        else:
            why = check_value(a, _attr(n, a) or "", ids)
        if why:
            out.append(f"{where}: {a}={_attr(n, a)!r}: {why}")

    role = None
    explicit = False
    if _has(n, "role"):
        toks = [t for t in _ROLE_WS.split(_attr(n, "role") or "") if t]   # aria-v10: as Chromium splits it
        pick = next((i for i, t in enumerate(toks) if not _skip_why(n, t.lower())), None)
        if not toks:
            out.append(f"{where}: role=\"\" names no role (drop the attribute)")
        elif len(toks) > 1:
            said = (f"{where}: role={_attr(n, 'role')!r} lists {len(toks)} roles; give exactly one "
                    "(fallback roles confuse more screen readers than they help)")
            if pick is not None:   # aria-v10: which one Chromium uses, and why it passed the others
                passed = [f"{t!r} ({_skip_why(n, t.lower())})" for t in toks[:pick]]
                said += f"; Chromium reads it as \"{toks[pick].lower()}\""
                if passed:
                    said += f", passing over {', '.join(passed)}"
            out.append(said)
        for tok in toks[pick:pick + 1] if pick is not None else toks[:1]:
            r = tok.lower()
            if r in _CHROMIUM_ONLY:
                out.append(f"{where}: role={tok!r} is for browsers, not pages (ARIA 1.2 asks authors not to "
                           "write it, and the ARIA tables here come from axe-core, which has no entry for "
                           "it); drop it, a plain <div> or <span> is already generic")
            elif r not in T.ROLES:
                out.append(f"{where}: role={tok!r} isn't an ARIA role{_near(r, T.ROLES)}; screen readers ignore it")
            elif T.ROLES[r][0] == "abstract":
                out.append(f"{where}: role={tok!r} is an abstract role, for the ARIA spec only; pick a real one")
            elif T.ROLES[r][4]:
                out.append(f"{where}: role={tok!r} is deprecated; screen readers may not support it")
            else:
                role, explicit = r, True
            if tok != r and r in T.ROLES:
                out.append(f"{where}: write the role in lowercase ({r!r})")
    if role is None and not _has(n, "role"):
        role = implicit_role(n, ids)

    if explicit:
        _kind, required, allowed, prohibited, _dep = T.ROLES[role]
        skip = (role == "separator" and not _focusable(n)) \
            or (role == "combobox" and (_attr(n, "aria-expanded") or "").strip().lower() == "false") \
            or (role == "slider" and (_attr(n, "aria-valuetext") or "").strip())
        if not skip:
            have = set(_implicit_attrs(n))
            for req in required:
                if not (_attr(n, req) or "").strip() and req not in have:
                    out.append(f"{where}: role=\"{role}\" needs {req} (a screen reader can't tell its state without it)")
        used = [p for p in prohibited if (_attr(n, p) or "").strip(_ASCII_WS)]   # aria-v20: as Chromium
        if used and role in _PRESENTATIONAL and not none_sticks(n):
            # aria-v20: a name undoes role="none" in Chromium, so it isn't ignored
            said = none_name_problem(n, role, used, ids)
            if said:
                out.append(f"{where}: {said}")
        else:
            for p in used:
                out.append(f"{where}: role=\"{role}\" may not have {p} (screen readers ignore it there)")
        if not used and role in _PRESENTATIONAL and not none_sticks(n):
            # aria-v21: something else undoes role="none" in Chromium, with nothing said until now
            said = none_undone_problem(n, role, ids)
            if said:
                out.append(f"{where}: {said}")
    elif not _has(n, "role"):
        no_name = n.tag in T.NAMING_PROHIBITED or n.tag not in T.HTML_ELEMENTS \
            or (n.tag in ("a", "area") and not _has(n, "href"))
        if no_name:
            for p in ("aria-label", "aria-labelledby"):
                if (_attr(n, p) or "").strip():
                    out.append(f"{where}: {_a(n.tag)} with no role can't be named, so screen readers ignore "
                               f"its {p} (give it a role, or put the words in the text)")

    if _has(n, "role") and not explicit:
        return out  # the role itself is the problem; what it allows means nothing yet
    if role is not None:
        _kind, required, allowed, _p, _dep = T.ROLES[role]
        ok = _GLOBAL | set(required) | set(allowed)
        what = f"role \"{role}\"" if explicit else f"{_a(n.tag)} (role \"{role}\")"
        if explicit and role.startswith("doc-"):
            # axe-core reads a DPUB `doc-*` role as the element's own HTML role when it checks
            # which attributes fit, so take only what both readings allow
            base = implicit_role(n, ids)
            base_ok = _GLOBAL if base is None else _GLOBAL | set(T.ROLES[base][1]) | set(T.ROLES[base][2])
            ok &= base_ok
            what += f" on {_a(n.tag)}"
    else:
        ok = _GLOBAL
        what = f"{_a(n.tag)} with no role"
    for a in known:
        if a not in ok:
            out.append(f"{where}: {a} isn't supported on {what}, so screen readers ignore it")
    return out


# --- `aria-v2`: required parent and child roles (axe-core's aria-required-parent/-children) ---

_PRESENTATIONAL = ("presentation", "none")
_OWN_GROUP_ROLES = ("listitem", "treeitem")  # axe-core's ownGroupRoles option
_NEVER_SHOWN = frozenset({"script", "style", "template", "noscript", "head", "title", "meta",
                          "link", "base"})
# an element whose HTML role comes from its parent's (`<li>` in a `<ul role="none">` is no
# list item either): axe-core's inheritsPresentationChain
_INHERITS = {"tr": ("thead", "tbody", "tfoot", "table"), "thead": ("table",), "tbody": ("table",),
             "tfoot": ("table",), "li": ("ol", "ul"), "dt": ("dl", "div"), "dd": ("dl", "div"),
             "div": ("dl",)}


# --- `aria-v10`: a role attribute with more than one word, read the way Chromium reads it ---
# Chromium (`ax_object.cc`: `FirstValidRoleInRoleString`) splits `role` at ASCII whitespace
# (vertical tab included; a comma or a no-break space doesn't split) and takes the first word it
# knows, in any case, that fits: it skips made-up words, abstract roles, axe-core's `text`, a
# `region` or `form` with no name, and (`role_pick` with `taken`) a list item, option or tree item
# outside its container (`aria-v9`). It knows `generic`, which axe-core's tables don't. Recorded
# in `tests/fallback_roles_chromium.json`.
_ROLE_WS = re.compile(r"[ \t\n\v\f\r]+")
_CHROMIUM_ONLY = frozenset({"generic"})
_NOT_CHROMIUM = frozenset({"text"})
_NEEDS_NAME = frozenset({"region", "form"})


def role_words(n) -> list[str]:
    """The words of `n`'s role attribute, lowercase, as Chromium splits them."""
    return [t for t in _ROLE_WS.split((_attr(n, "role") or "").lower()) if t]


def known_word(w: str) -> bool:
    """A role word Chromium knows and doesn't skip on its own (not abstract, not `text`)."""
    return w in _CHROMIUM_ONLY or (w in T.ROLES and T.ROLES[w][0] != "abstract" and w not in _NOT_CHROMIUM)


def _page_ids(n) -> dict | None:
    """id -> first element with it, for the page `n` is on (worked out once per page), or None
    when the page can't be walked."""
    root = n
    while root.parent is not None:
        root = root.parent
    got = getattr(root, "_aria_v10_ids", None)
    if got is None and hasattr(root, "walk"):
        got = {}
        for m in root.walk():
            i = _attr(m, "id") if hasattr(m, "attrs") else None
            if i and i not in got:
                got[i] = m
        try:
            root._aria_v10_ids = got
        except AttributeError:   # pragma: no cover - a node type that takes no new attributes
            pass
    return got


# `aria-v11`: what Chromium counts as a name when it decides whether to keep `region` or `form`
# (`ax_object.cc`: `DetermineAriaRole`, `IsNameFromAuthorAttribute`, `IsNameFromAriaAttribute`,
# `HasAriaLabelledbyElements`, `StringImpl::ContainsOnlyWhitespaceOrEmpty`). Recorded in
# `tests/region_names_chromium.json`.
_ASCII_WS = " \t\n\v\f\r"
_LABELLEDBY = ("aria-labelledby", "aria-labeledby")


def _chromium_named(n) -> bool:
    """`aria-v11`: whether Chromium finds a name the page wrote for `n` itself: an `aria-label`
    holding anything but ASCII whitespace (a no-break space or an em space is a name to Chromium,
    though Python's `str.strip` removes it), a `title` attribute at all (even `title=""`), or an
    `aria-labelledby` (or the misspelled `aria-labeledby`, which Chromium also reads) with at
    least one id that is on the page. Until 0.5.309 a blank `title`, `aria-labeledby` and a label
    of Unicode spaces didn't count here."""
    if (_attr(n, "aria-label") or "").strip(_ASCII_WS) or _has(n, "title"):
        return True
    refs = [r for a in _LABELLEDBY for r in _tokens(_attr(n, a))]
    if not refs:
        return False
    ids = _page_ids(n)
    return ids is None or any(r in ids for r in refs)


def _keeps_unnamed(n) -> bool:
    """`aria-v11`: Chromium keeps `region` or `form` with no name when the element has an
    `aria-roledescription` attribute at all (even an empty one), so the description is spoken."""
    return _has(n, "aria-roledescription")


def _skip_why(n, w: str) -> str | None:
    """Why Chromium passes over word `w` of `n`'s role on its own, or None when it takes it."""
    if w in T.ROLES and T.ROLES[w][0] == "abstract":
        return "is abstract"
    if not known_word(w):
        return f"isn't a role it knows{_near(w, T.ROLES)}"
    if w in _NEEDS_NAME and not _chromium_named(n) and not _keeps_unnamed(n):
        return "needs a name first"
    return None


def role_pick(n, ids: dict | None = None, taken: dict | None = None, after: str | None = None) -> str | None:
    """`aria-v10`: the word of `n`'s role attribute Chromium uses, or None when it uses none of
    them (then the element's tag decides). With `taken` (from `owns_graph`), a list item, option or
    tree item outside its container is passed over too (`aria-v9`). With `after`, only words
    after the first `after` count."""
    words = role_words(n)
    if after is not None:
        words = words[words.index(after) + 1:] if after in words else []
    for w in words:
        if _skip_why(n, w):
            continue
        if taken is not None and w in _ITEM_HOME and _orphaned_as(n, w, ids or {}, taken):
            continue
        return w
    return None


def none_sticks(n) -> bool:
    """`aria-v10`: True when Chromium reaches `none` or `presentation` on `n` only by passing over
    a `region` or `form` with no name; then focus or a global attribute doesn't bring the tag's
    own role back (`<button role="form none">` is left out, `<button role="foo none">` stays a
    button), as Chromium settles the name rule after that check."""
    for w in role_words(n):
        if w in _NEEDS_NAME and _skip_why(n, w):
            return True
        if not _skip_why(n, w):
            return False
    return False


def explicit_role(n, dpub: bool = False) -> str | None:
    """The role `n`'s role attribute gives it, read the way Chromium reads it (`role_pick`; until
    0.5.308 the whole attribute was read as one word, the way axe-core's `getExplicitRole` does);
    `doc-*` roles only with `dpub`, and `generic` (which Chromium knows and axe-core's tables
    don't) as itself, so the tag's own role isn't used in its place."""
    r = role_pick(n)
    if r is not None and not dpub and r.startswith("doc-"):
        return None
    return r


# `aria-v11`: the attributes that bring an element's own role back over `role="none"` or
# `"presentation"` in Chromium (`ax_object.cc`: `DoesUndoRolePresentation`). axe-core's list of
# global attributes (`_GLOBAL`) also holds aria-disabled, aria-errormessage, aria-haspopup,
# aria-hidden, aria-invalid, aria-dropeffect, aria-grabbed and aria-actions, which Chromium
# doesn't count here, and lacks the misspelled aria-labeledby, which it does. Recorded in
# `tests/region_names_chromium.json`.
_UNDOES_NONE = frozenset({
    "aria-atomic", "aria-braillelabel", "aria-brailleroledescription", "aria-busy", "aria-controls",
    "aria-current", "aria-describedby", "aria-description", "aria-details", "aria-flowto",
    "aria-keyshortcuts", "aria-label", "aria-labeledby", "aria-labelledby", "aria-live", "aria-owns",
    "aria-relevant", "aria-roledescription"})


def _conflict(n) -> bool:
    """Focus or one of Chromium's global attributes (`_UNDOES_NONE`, `aria-v11`; until 0.5.309
    axe-core's list) overrides `role="none"`/`"presentation"`: the element keeps its own role."""
    return any(a in _UNDOES_NONE for a in n.attrs) or _focusable(n)


# `aria-v16`: Chromium keeps an `<li>` a list item only when its parent `<ul>`, `<ol>` or `<menu>` has
# no role attribute, an empty one, or one written exactly `list` or `directory` (recorded in
# `tests/list_item_roles_chromium.json`)
_LIST_TAGS = ("ul", "ol", "menu")
_LIST_KEEPS = ("list", "directory")


def li_dropped(n) -> bool:
    """`aria-v16`: True when `n` is an `<li>` whose parent `<ul>`, `<ol>` or `<menu>` has a role
    attribute that isn't empty and isn't, character for character, `list` or `directory`
    (`role="menu"`, `"tablist"`, `"none"`, but also `"LIST"`, `" list"` or `"list foo"`, which
    Chromium reads as a list). Chromium then marks the `<li>` ignored, whatever focus or global
    attributes it has, unless a role word of its own takes over (`resolved_role` reads that first).
    axe-core keeps it a `listitem` unless the list is `role="none"`/`"presentation"`."""
    p = n.parent
    if n.tag != "li" or p is None or p.tag not in _LIST_TAGS:
        return False
    raw = _attr(p, "role")
    return bool(raw) and raw not in _LIST_KEEPS


def _name_said(n, ids: dict | None) -> str:
    """`aria-v20`: the name Chromium gives `n` from its own label attributes, as words for a
    message: an `aria-labelledby` naming an id on the page wins, then an `aria-label` holding
    anything but ASCII whitespace; "" when neither gives one (Chromium then names it from its
    content, as usual)."""
    refs = _tokens(_attr(n, "aria-labelledby"))
    have = ids if ids is not None else (_page_ids(n) or {})
    if any(r in have for r in refs):
        return " and names it from its aria-labelledby"
    label = (_attr(n, "aria-label") or "").strip(_ASCII_WS)
    if label and not label.strip():
        return f" and names it \"{label}\" (only Unicode spaces, which Chromium counts as a name)"
    if label:
        return f" and names it \"{label}\""
    return ""


def none_name_problem(n, role: str, used: list[str], ids: dict | None = None) -> str | None:
    """`aria-v20`: the message for `role="none"`/`"presentation"` with a non-empty `aria-label`
    or `aria-labelledby` (`used`), which ARIA prohibits there. Until 0.5.320 it said "(screen
    readers ignore it there)", but Chromium 159 (recorded in `tests/none_names_chromium.json`)
    does the opposite: any such attribute undoes the `none`, the element keeps its own role, and
    a label with text is its name. None when `dropped_items_problem` already says this for a
    list (it names the same attribute and the same fix). Not for a `none` that sticks because
    Chromium reached it by passing over an unnamed `region` or `form` (`none_sticks`): there the
    label really is ignored, and the old message stays."""
    if dropped_items_problem(n, ids) is not None:
        return None
    attrs = " and ".join(used)
    r = chromium_role(n, ids or _page_ids(n) or {}, None)
    if r is not None:
        became = f"Chromium reads this <{n.tag}> as \"{r}\""
        keep = f"drop role=\"{role}\" to keep its role \"{r}\""
    else:
        became = f"Chromium keeps this <{n.tag}> in its accessibility tree instead of hiding it"
        keep = f"drop role=\"{role}\" if it should stay"
    return (f"role=\"{role}\" may not have {attrs}, and Chromium doesn't ignore it there: a label "
            f"attribute undoes role=\"{role}\", so {became}{_name_said(n, ids)}; remove {attrs} so "
            f"role=\"{role}\" hides it as meant, or {keep}")


def none_undone_problem(n, role: str, ids: dict | None = None) -> str | None:
    """`aria-v21`: the message for `role="none"`/`"presentation"` that Chromium 159 undoes for a
    reason other than a label with text (`none_name_problem`, `aria-v20`): an attribute in
    `_UNDOES_NONE` even when empty (`aria-label=""`, `aria-describedby`, `aria-live`, ...), or
    focus (a `tabindex`, `contenteditable`, or a tag that takes focus itself, such as a `<button>`
    or a link with `href`; a disabled control doesn't). Recorded in
    `tests/none_undone_chromium.json`; until 0.5.322 nothing was said, so the page's author took
    the element to be hidden while a screen reader announced its role. None when Chromium then
    reads it as `generic` (nothing is announced), when `dropped_items_problem` already covers a
    list, or when the `none` sticks (`none_sticks`; the caller checks)."""
    if not _conflict(n) or dropped_items_problem(n, ids) is not None:
        return None
    r = chromium_role(n, ids or _page_ids(n) or {}, None)
    if r is None:
        return None
    head = f"role=\"{role}\" doesn't hide this <{n.tag}>"
    if _tag_focus(n):
        return (f"{head}: Chromium never hides an element that takes focus, so it reads it as \"{r}\"; "
                f"drop role=\"{role}\", or use an element that doesn't take focus if it isn't meant to be "
                f"{'an' if r[0] in 'aeiou' else 'a'} \"{r}\"")
    why = []
    for a in n.attrs:
        if a in _UNDOES_NONE:
            blank = not (_attr(n, a) or "").strip(_ASCII_WS)
            why.append((a, f"{a} (even empty)" if blank else a))
    if html_int(_attr(n, "tabindex")) is not None:
        why.append(("tabindex", "tabindex (it makes the element focusable)"))
    if _editing_host(n):
        why.append(("contenteditable", "contenteditable (it makes the element focusable)"))
    said = " and ".join(w for _a_, w in why)
    names = " and ".join(a for a, _w in why)
    verb = "undoes" if len(why) == 1 else "undo"
    return (f"{head}: {said} {verb} role=\"{role}\" in Chromium, so it reads it as \"{r}\"; remove "
            f"{names} so role=\"{role}\" hides it as meant, or drop role=\"{role}\" to keep its role \"{r}\"")


def _undoers(n) -> list[str]:
    """`aria-v17`: the attributes that undo `n`'s `role="none"`/`"presentation"` in Chromium (the
    focus one first, then `_UNDOES_NONE` in page order)."""
    out = []
    if _focusable(n):
        out.extend(a for a in ("tabindex", "contenteditable") if a in n.attrs)
    out.extend(a for a in n.attrs if a in _UNDOES_NONE)
    return out


def dropped_items_problem(n, ids: dict | None = None, taken: dict | None = None) -> str | None:
    """`aria-v16`: why a `<ul>`, `<ol>` or `<menu>` that is still a list to Chromium has list
    items Chromium drops (`li_dropped`): its role attribute reads as `list` or `directory`, or as
    no role at all (`"LIST"`, `" list"`, `"list foo"`, `" "`, `"foo"`), but isn't written exactly
    `list` or `directory`. `aria-v17`: or it is `role="none"`/`"presentation"` and focus or a
    global attribute undoes that, so Chromium reads it as a list again (`chromium_role`) and still
    drops its items. A list whose `role="none"` holds has no message (its items are meant to go).
    None when no `<li>` right inside it loses its role."""
    if n.tag not in _LIST_TAGS:
        return None
    raw = _attr(n, "role")
    if not raw or raw in _LIST_KEEPS:
        return None
    e = explicit_role(n)
    undone = e in _PRESENTATIONAL
    if undone:   # aria-v17: only when Chromium reads it as a list again
        if not _conflict(n) or chromium_role(n, ids or {}, taken) != "list":
            return None
    elif e is not None and _CHROMIUM_SAME.get(e, e) != "list":
        return None
    lost = [c for c in _elements(n) if c.tag == "li" and not screen_hidden(c) and li_dropped(c)
            and _ax_role(c, ids or {}, taken) is None]
    if not lost:
        return None
    many = f"the {len(lost)} <li>" if len(lost) > 1 else "its <li>"
    if undone:
        by = " and ".join(_undoers(n)) or "focus"
        return (f"role=\"{raw}\" is undone by {by}, so Chromium reads this <{n.tag}> as a list again "
                f"but still drops the list-item role of {many}, and a screen reader announces a "
                f"list with nothing in it; remove {by} so role=\"{raw}\" hides the list as meant, or "
                f"drop role=\"{raw}\" to keep a real list")
    return (f"role=\"{raw}\" isn't written exactly \"list\", so Chromium drops the list-item role of "
            f"{many} in this <{n.tag}> and a screen reader announces a list with nothing in it; write "
            f"role=\"list\" exactly (lowercase, one word, no spaces) or drop the role attribute")


def _inherited(n) -> str | None:
    names = _INHERITS.get(n.tag)
    p = n.parent
    if li_dropped(n):   # aria-v16: Chromium drops an <li> whose list's role isn't written "list"
        pr = explicit_role(p)
        return pr if pr in _PRESENTATIONAL and not _conflict(p) else "none"
    if not names or p is None or p.tag not in names:
        return None
    pr = explicit_role(p)
    if pr in _PRESENTATIONAL and not _conflict(p):
        return pr
    if pr:
        return None
    return _inherited(p)


def _implicit_resolved(n, ids) -> str | None:
    r = implicit_role(n, ids)
    return None if r is None else (_inherited(n) or r)


def resolved_role(n, ids: dict | None = None) -> str | None:
    """The role a screen reader gives an element, with "none"/"presentation" read as no role
    (axe-core's `getRole(node, {noPresentational: true})`)."""
    e = explicit_role(n)
    if e is None:
        r = _implicit_resolved(n, ids)
    elif e not in _PRESENTATIONAL:
        r = e
    elif _conflict(n) and not none_sticks(n):
        r = None if "-" in n.tag else _implicit_resolved(n, ids)
    else:
        r = e
    return None if r in _PRESENTATIONAL or r == "generic" else r


# --- `aria-v24`: what the browser's own stylesheet hides, and a style attribute that shows it ---
# Chromium 159 hides the `hidden` attribute (except `hidden="until-found"`, written exactly so in
# any letter case), a `<dialog>` without `open` and a `<datalist>` with `display: none` from its
# own stylesheet, so a `display` in the element's `style` attribute shows it again, with any value
# CSS accepts except `none` and `revert-layer` (and `revert` for the dialog and the datalist, whose
# rule `revert` goes back to; the `hidden` attribute is a hint `revert` drops). The last valid
# `display` wins and `!important` beats the rest; an invalid one (`display: bogus`, `'block'`,
# `bl/**/ock`) is skipped. Recorded in `tests/ua_hidden_chromium.json`.
_CSS_WS = "[ \t\n\r\f]"
_DISPLAY_ONE = frozenset({
    "none", "contents", "block", "inline", "inline-block", "flow-root", "flex", "inline-flex", "grid",
    "inline-grid", "table", "inline-table", "table-row-group", "table-header-group",
    "table-footer-group", "table-row", "table-cell", "table-column-group", "table-column",
    "table-caption", "list-item", "ruby", "ruby-text", "math", "-webkit-box", "-webkit-inline-box",
    "-webkit-flex", "-webkit-inline-flex", "initial", "inherit", "unset", "revert", "revert-layer"})
_DISPLAY_OUTSIDE = frozenset({"block", "inline"})
_DISPLAY_INSIDE = frozenset({"flow", "flow-root", "table", "flex", "grid", "ruby", "math"})
_CSS_COMMENT = re.compile(r"/\*.*?(?:\*/|\Z)", re.S)
_CSS_ESCAPE = re.compile(r"\\(?:([0-9a-fA-F]{1,6})[ \t\n\r\f]?|([^\n\r\f0-9a-fA-F]))")
_IMPORTANT = re.compile(rf"!{_CSS_WS}*important{_CSS_WS}*\Z", re.I)


def _css_unescape(s: str) -> str:
    def one(m):
        if m.group(2) is not None:
            return m.group(2)
        cp = int(m.group(1), 16)
        return chr(cp) if 0 < cp <= 0x10FFFF and not 0xD800 <= cp <= 0xDFFF else "\ufffd"
    return _CSS_ESCAPE.sub(one, s)


def _split_decls(style: str) -> list[str]:
    """The declarations of a style attribute, split at `;` outside quotes, parentheses and
    escapes (comments already removed)."""
    out, cur, depth, quote, i = [], [], 0, None, 0
    while i < len(style):
        ch = style[i]
        if ch == "\\" and i + 1 < len(style):
            cur.append(style[i:i + 2])
            i += 2
            continue
        if quote:
            quote = None if ch == quote else quote
        elif ch in "\"'":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}" and depth:
            depth -= 1
        elif ch == ";" and not depth:
            out.append("".join(cur))
            cur = []
            i += 1
            continue
        cur.append(ch)
        i += 1
    out.append("".join(cur))
    return out


def display_value_ok(value: str) -> bool:
    """`aria-v24`: True when Chromium 159 accepts `value` (lowercase, no `!important`) for
    `display`: one keyword of `_DISPLAY_ONE`, or CSS Display 3's two-keyword forms (`block flow`,
    `flex inline`, `inline list-item`, ...). `run-in` and `grid-lanes` aren't accepted."""
    words = [w for w in re.split(f"{_CSS_WS}+", value) if w]
    if len(words) == 1:
        return words[0] in _DISPLAY_ONE
    if not 2 <= len(words) <= 3 or len(set(words)) != len(words):
        return False
    outside = [w for w in words if w in _DISPLAY_OUTSIDE]
    inside = [w for w in words if w in _DISPLAY_INSIDE]
    item = [w for w in words if w == "list-item"]
    if len(outside) + len(inside) + len(item) != len(words) or len(outside) > 1 or len(inside) > 1:
        return False
    if item:
        return not inside or inside[0] in ("flow", "flow-root")
    return len(words) == 2


def cascade(style_decl: tuple[str | None, bool], sheet: tuple[str, bool] | None) -> str | None:
    """`aria-v27` (moved here from `a11y_check._declared`, where `sheet-display-v1` wrote it): one
    property's value from the `style` attribute's declaration and the sheets' winner: `!important`
    in `style`, then `!important` in a sheet, then `style`, then a sheet; `revert-layer` in `style`
    goes back to the sheets' value, not past it."""
    value, important = style_decl
    if sheet is None or (value not in (None, "revert-layer") and (important or not sheet[1])):
        return value
    return sheet[0]


def author_display(n) -> str | None:
    """`aria-v27`: the `display` the page's author gives `n`: its `style` attribute
    (`inline_display`) in the cascade with the stylesheets' winner that `a11y_check.apply_sheets`
    put on it (`sheet`); with no sheets applied, exactly `inline_display`."""
    return cascade(display_decl(_attr(n, "style") or ""), getattr(n, "sheet", None))


def inline_display(n) -> str | None:
    """`aria-v24`: the `display` value `n`'s own `style` attribute gives it (lowercase, one space
    between words), or None when it has no valid one. Comments and CSS escapes are read the way
    CSS reads them; the last valid declaration wins, one with `!important` over any without."""
    return display_decl(_attr(n, "style") or "")[0]


def display_decl(style: str) -> tuple[str | None, bool]:
    """`inline_display`'s reading of one block of declarations (a `style` attribute, or the inside
    of a stylesheet rule's braces; split out in 0.5.329 for `a11y_check`'s `sheet-display-v1`):
    (the winning valid `display` value or None, whether it has `!important`)."""
    return css_decl(style, "display", display_value_ok)


# `visibility-v1` (0.5.331, for `a11y_check`'s Tab order): the values Chromium 159 accepts for
# `visibility`, the CSS-wide keywords included. Any other value is skipped, like a bad `display`.
VISIBILITY_VALUES = frozenset({"visible", "hidden", "collapse",
                               "initial", "inherit", "unset", "revert", "revert-layer"})


def visibility_decl(style: str) -> tuple[str | None, bool]:
    """`visibility-v1`: `display_decl`'s reading for `visibility`: (the winning valid value or
    None, whether it has `!important`)."""
    return css_decl(style, "visibility", lambda v: v in VISIBILITY_VALUES)


def css_decl(style: str, prop: str, ok) -> tuple[str | None, bool]:
    """One property's winning declaration in a block of declarations (`display_decl`'s reading,
    split out in 0.5.331 so `visibility` is read the same way): comments and CSS escapes read the
    way CSS reads them, a value `ok` refuses skipped, the last valid one winning and one with
    `!important` over any without. (value lowercased with one space between words or None,
    whether it has `!important`)."""
    if not style or prop not in _css_unescape(style).lower():
        return None, False
    style = _CSS_COMMENT.sub(" ", style)
    best, best_important = None, False
    for part in _split_decls(style):
        name, colon, value = part.partition(":")
        if not colon or _css_unescape(name).strip(" \t\n\r\f").lower() != prop:
            continue
        important = bool(_IMPORTANT.search(value))
        if important:
            value = value[:value.rfind("!")]
        value = " ".join(w for w in re.split(f"{_CSS_WS}+", _css_unescape(value).lower()) if w)
        if not ok(value):
            continue
        if important or not best_important:
            best, best_important = value, important
    return best, best_important


def _sheet_hidden(n) -> tuple[bool, bool]:
    """`aria-v24`: (the `hidden` attribute hides `n`, the stylesheet's own rule does): a `hidden`
    not written `until-found`, and a `<dialog>` with no `open` or a `<datalist>`."""
    by_attr = _has(n, "hidden") and (_attr(n, "hidden") or "").lower() != "until-found"
    by_attr = by_attr and not in_svg(n)   # aria-v25: `hidden` is HTML's; an SVG element ignores it
    by_sheet = (n.tag == "dialog" and not _has(n, "open")) or n.tag == "datalist"
    return by_attr, by_sheet


# `aria-v24`: `hidden="until-found"` gives an element `content-visibility: hidden` instead: it
# stays, and what it holds is left out, but only when it draws a box that can hide its contents
# (a block, inline-block, flex, grid, list item or table cell; not an inline box, `contents`, a
# table, a table row or caption, `ruby` or `math`). The box is the `display` in `style`, or else
# the one HTML's stylesheet gives the tag (`_BLOCK_TAGS` and `_TAG_DISPLAY`; any other tag is
# inline). A `<dialog>` is positioned absolutely by that stylesheet, so its box is always made
# block-level (`display: inline` draws a block): only `contents` or a table keep what it holds.
_BLOCK_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "body", "center", "dd", "details", "dialog", "dir",
    "div", "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4",
    "h5", "h6", "header", "hgroup", "hr", "html", "legend", "listing", "main", "menu", "nav", "ol",
    "p", "plaintext", "pre", "search", "section", "ul", "xmp", "optgroup", "option", "datalist"})
_TAG_DISPLAY = {"li": "list-item", "summary": "list-item", "td": "table-cell", "th": "table-cell",
                "caption": "table-caption", "button": "inline-block", "table": "table", "tr": "table-row",
                "tbody": "table-row-group", "thead": "table-header-group", "tfoot": "table-footer-group"}
_CONTAINS = frozenset({"block", "inline-block", "flow-root", "flex", "inline-flex", "grid", "inline-grid",
                       "table-cell", "-webkit-box", "-webkit-inline-box", "-webkit-flex",
                       "-webkit-inline-flex"})


def box_display(n) -> str:
    """`aria-v24`: the `display` `n` draws with, from its `style` attribute (`inline_display`) or
    else its tag; `initial` and `unset` are `inline`, `inherit` is the parent's, and `revert` and
    `revert-layer` go back to the tag's. `aria-v27`: the stylesheets count too (`author_display`)."""
    d = author_display(n)
    if d in ("initial", "unset"):
        return "inline"
    if d == "inherit":
        return box_display(n.parent) if getattr(n.parent, "tag", "#document") != "#document" else "inline"
    if d is None or d in ("revert", "revert-layer"):
        return "block" if n.tag in _BLOCK_TAGS else _TAG_DISPLAY.get(n.tag, "inline")
    return d


def _hides_contents(n) -> bool:
    """`aria-v24`: True when `n` has `hidden="until-found"` and a box that hides what it holds."""
    if not _has(n, "hidden") or (_attr(n, "hidden") or "").lower() != "until-found" or in_svg(n):
        return False
    return display_hides_contents(n, box_display(n))


def display_hides_contents(n, display: str) -> bool:
    """`aria-v24`: True when `n`, drawn with `display`, makes a box that can hide what it holds
    (split out in 0.5.328 so `a11y_check`'s `display-v1` can pass a blockified `display`)."""
    words = display.split()
    w = set(words)
    if w == {"contents"} or w & {"table", "inline-table"}:
        return False
    if n.tag == "dialog":   # always block-level: `inline` draws a block, `table-row` a block...
        return True
    if "list-item" in w:
        return "inline" not in w or "flow-root" in w
    if len(words) == 1:
        return words[0] in _CONTAINS
    return "block" in w or bool(w & {"flow-root", "flex", "grid"})


def not_drawn(n) -> bool:
    """`aria-v24`: True when `n` gets `display: none`: from its `style` attribute, or from the
    browser's stylesheet (`_sheet_hidden`) with no `display` in `style` that shows it again.
    `aria-v27`: the page's stylesheets count like `style` (`author_display`)."""
    d = author_display(n)
    if d == "none":
        return True
    by_attr, by_sheet = _sheet_hidden(n)
    if not (by_attr or by_sheet):
        return False
    return d is None or d == "revert-layer" or (d == "revert" and by_sheet)


# --- `aria-v25`: SVG drawn inside the page ---
# Recorded in Chromium 159 (`tests/svg_roles_chromium.json`). An element is an SVG element when it
# is an `<svg>` or sits inside one with no `<foreignObject>` in between (what that holds is HTML
# again). The roles Chromium gives SVG tags when the tag decides; every one of them except the
# outermost `<svg>` only when `_svg_kept` (the outermost: see `svg_role`).
_SVG_SHAPES = frozenset({"circle", "ellipse", "line", "path", "polygon", "polyline", "rect"})
_SVG_TAG_ROLES = {"svg": "group", "g": "group", "a": "group", "foreignobject": "group",
                  "use": "graphics-object", "image": "img", **{t: "graphics-symbol" for t in _SVG_SHAPES}}


def in_svg(n) -> bool:
    """`aria-v25`: True when `n` is an SVG element: an `<svg>`, or inside one with no
    `<foreignObject>` between them (a `<foreignObject>` itself is still SVG)."""
    for v in (n, *_ancestors(n)):
        if v.tag == "foreignobject" and v is not n:
            return False
        if v.tag == "svg":
            return True
    return False


def svg_root(n) -> bool:
    """`aria-v25`: True for an `<svg>` that sits in the page itself (its parent isn't SVG)."""
    return n.tag == "svg" and (n.parent is None or not in_svg(n.parent))


def _svg_kept(n) -> bool:
    """`aria-v25`: True when Chromium 159 keeps SVG element `n` with its tag's role: it has an
    attribute in `_UNDOES_NONE` (even empty; `aria-labelledby` naming nothing counts), takes focus
    (`tabindex`; `focusable` and `contenteditable` don't count), holds a `<title>` (even empty) or
    has an `aria-hidden` that isn't `true`. Only the first two undo `role="none"` on it
    (`_conflict`); a `<title>` or `aria-hidden="false"` doesn't."""
    return any(a in _UNDOES_NONE for a in n.attrs) or _focusable(n) or _has(n, "aria-hidden") \
        or any(c.tag == "title" for c in _elements(n))


def svg_not_drawn(n) -> bool:
    """`aria-v25`: True for an SVG element Chromium 159 leaves out with all it holds because it
    isn't drawn where it is written: a `<symbol>` (drawn only through a `<use>`), and a
    `<foreignObject>` inside a `<defs>` (the HTML in it gets no box). Other SVG elements inside a
    `<defs>` stay in the tree (a `<defs><g aria-label="x">` is a `group`)."""
    if n.tag == "symbol":
        return in_svg(n)
    return n.tag == "foreignobject" and in_svg(n) and any(a.tag == "defs" for a in _ancestors(n))


def _svg_something_kept(root, ids: dict) -> bool:
    """`aria-v25`: True when something inside the `<svg>` `root` is kept in Chromium 159's tree, so
    the root isn't an image but `SvgRoot`: a `<text>` with text or a global attribute, a link, an
    element with a role of its own (`role="img"`) or kept with its tag's role (`_svg_kept`), or
    content in a `<foreignObject>` (text, or any element that isn't hidden). What a `<symbol>`
    holds doesn't count (it isn't drawn where it's written); what a `<defs>`, `<clipPath>` or
    `<mask>` holds does (recorded, not guessed), and so does any SVG element `_svg_kept` would
    keep, whatever its tag (a `<defs aria-label="x">` is a `generic` there)."""
    todo = list(_elements(root))
    while todo:
        d = todo.pop()
        if screen_hidden(d):   # a <symbol> too (`svg_not_drawn`)
            if invisible(d):   # aria-v26: `visibility: visible` inside it can still be kept
                todo.extend(_elements(d))
            continue
        if not in_svg(d):
            return True   # an HTML element inside a <foreignObject>
        if d.tag == "foreignobject" and any(isinstance(c, str) and c.strip(_ASCII_WS) for c in d.children):
            return True   # its own text; the elements inside it are read one by one
        if d.tag == "text" and _text(d).strip(_ASCII_WS):
            return True
        if d.tag == "a" and _has(d, "href"):
            return True
        w = role_pick(d)
        if w is not None and w not in _PRESENTATIONAL and w != "generic":
            return True
        if w in _PRESENTATIONAL:   # kept only when undone (a <title> or aria-hidden doesn't)
            if _conflict(d) and not none_sticks(d):
                return True
        elif _svg_kept(d):
            return True
        todo.extend(_elements(d))
    return False


def svg_role(n, ids: dict) -> str | None:
    """`aria-v25`: the role Chromium 159 gives SVG element `n` when its tag decides, or None. The
    outermost `<svg>` is `img` when it holds any element or is named, focusable or has a global
    attribute or an `aria-hidden` that isn't `true` (that one doesn't undo `role="none"`), unless something inside it is kept (`_svg_something_kept`; then it is Chromium's
    own `SvgRoot`, not an ARIA role, read as None); an empty one is left out. Any other SVG tag in
    `_SVG_TAG_ROLES` has its role only when `_svg_kept` (an `<a>` with `href` never gets here: its
    tag makes it a `link` already)."""
    if svg_root(n):
        if not (_elements(n) or _svg_kept(n) or _has(n, "aria-hidden")):
            return None
        return None if _svg_something_kept(n, ids) else "img"
    return _SVG_TAG_ROLES.get(n.tag) if _svg_kept(n) else None


# `aria-v26` (0.5.334): `visibility` read the way Chromium 159's accessibility tree reads it
# (recorded in `tests/visibility_ax_chromium.json`). It is inherited: what a hidden element holds is
# left out too, unless it says `visibility: visible` itself. `inherit`, `unset`, `revert` and
# `revert-layer` take the parent's value, `initial` is `visible`; the last valid declaration in
# `style` wins, `!important` first (`css_decl`). SVG elements read their own `visibility`
# attribute when `style` gives none (or `revert-layer`); HTML ignores it. `aria-v27` (0.5.335):
# the page's stylesheets count too, read by `a11y_check.apply_sheets` (`sheet_vis`), as they do
# for the Tab order (`a11y_check.computed_visibility`).
_VIS_FROM_PARENT = frozenset({"inherit", "unset", "revert", "revert-layer"})


def _svg_visibility_attr(n) -> str | None:
    """`aria-v26`: the value an SVG element's own `visibility` attribute gives it, read as CSS reads
    it (escapes, comments, any letter case, spaces around it), or None when it has no valid one
    (`!important` makes it invalid). `a11y_check._svg_visibility_attr` reads it the same way."""
    v = _attr(n, "visibility")
    if v is None:
        return None
    v = _css_unescape(_CSS_COMMENT.sub(" ", v))
    v = " ".join(w for w in re.split(f"{_CSS_WS}+", v.lower()) if w)
    return v if v in VISIBILITY_VALUES else None


def declared_visibility(n) -> str | None:
    """`aria-v26`: the `visibility` the element's `style` gives it, else an SVG element's own
    attribute (also when `style` says `revert-layer`); None when neither does. `aria-v27`: the
    stylesheets' winner (`sheet_vis`, from `a11y_check.apply_sheets`) in the cascade with `style`."""
    d = cascade(visibility_decl(_attr(n, "style") or ""), getattr(n, "sheet_vis", None))
    if d in (None, "revert-layer") and in_svg(n):
        d = _svg_visibility_attr(n) or d
    return d


def computed_visibility(n) -> str:
    """`aria-v26`: `visible`, `hidden` or `collapse`, inherited from the parent unless `n` gives
    its own (a loop up the page, not recursion, so a very deep page can't overflow the stack)."""
    for a in (n, *_ancestors(n)):
        if a.parent is None:   # the parse root is no element
            return "visible"
        d = declared_visibility(a)
        if d is not None and d not in _VIS_FROM_PARENT:
            return "visible" if d == "initial" else d
    return "visible"


def invisible(n) -> bool:
    """`aria-v26`: True when `n`'s `visibility` computes to `hidden` or `collapse`: Chromium leaves
    it out of the tree (what it holds can come back with `visibility: visible`)."""
    return computed_visibility(n) != "visible"


def _hidden_here(n, itself: bool) -> bool:
    if n.tag in _NEVER_SHOWN or _has(n, "inert") or svg_not_drawn(n):   # aria-v25: svg_not_drawn
        return True
    if (_attr(n, "aria-hidden") or "").strip().lower() == "true":
        return True
    # aria-v24: until 0.5.324 any `hidden` hid, and `display:none` anywhere in `style` did (so
    # `display:none;display:block` did too), while a closed `<dialog>` and a `<datalist>` didn't
    if not_drawn(n) or (not itself and _hides_contents(n)):
        return True
    # aria-v26: until 0.5.333 `visibility:hidden` or `collapse` anywhere in the element's own
    # `style` hid it (so `visibility:hidden;visibility:visible` did too), and what it held wasn't
    if itself and invisible(n):
        return True
    p = n.parent
    if p is not None and p.tag == "details" and not _has(p, "open"):
        first = next((c for c in p.children if not isinstance(c, str) and c.tag == "summary"), None)
        return n is not first
    return False


def screen_hidden(n) -> bool:
    """True when neither the element nor anything around it reaches a screen reader."""
    m, itself = n, True
    while m is not None and m.parent is not None:  # the parse root is no element
        if _hidden_here(m, itself):
            return True
        m, itself = m.parent, False
    return False


def _elements(n) -> list:
    return [c for c in getattr(n, "children", []) if not isinstance(c, str)]


def _owned(n, ids: dict, taken: dict | None = None) -> list:
    """Children, then whatever `aria-owns` adds. With `taken` (from `owns_graph`, `aria-v8`),
    the way Chromium builds its accessibility tree (`_ax_kids`): children another element's
    `aria-owns` takes away are left out, an `aria-owns` that a hidden owner, a second owner or a
    loop makes void adds nothing, and an element never holds itself. Without it, axe-core's
    `getOwnedVirtual` (every id in the list added, wherever else it's claimed)."""
    if taken is not None:
        return _ax_kids(n, ids, taken) if taken else _elements(n)
    kids = _elements(n)
    refs = _tokens(_attr(n, "aria-owns"))
    if not refs:
        return kids
    owns: list = []
    taken: set[int] = set()
    for r in refs:
        m = ids.get(r)
        if m is not None and id(m) not in taken:
            taken.add(id(m))
            owns.append(m)
    return [k for k in kids if id(k) not in taken] + owns


# `aria-v13`: tags Chromium 159's tree calls `generic` when nothing gives them another role
# (recorded in `tests/wrapper_attrs_chromium.json`; custom elements too). Tags this checker gives
# no role but Chromium does (`<p>` paragraph, `<em>` emphasis, `<label>`, `<code>`, `<mark>`,
# `<time>`, `<del>`/`<s>`, `<ins>`, `<sub>`, `<sup>`, `<abbr>`, `<address>`, `<hgroup>`,
# `<blockquote>`, ...) aren't here.
_GENERIC_TAGS = frozenset({
    "a", "acronym", "b", "bdi", "bdo", "big", "center", "cite", "data", "div", "font", "i", "kbd",
    "nobr", "pre", "q", "samp", "section", "slot", "small", "span", "strike", "tt", "u", "var"})


def _chromium_generic(v) -> bool:
    """`aria-v13`: an element this checker gives no role that Chromium's tree calls `generic`
    (or leaves out), which Chromium looks through when it counts a set's items, whatever global
    ARIA attributes or focus it has (`ax_node.cc`: `IsIgnoredContainerForOrderedSet`). That
    holds too for any tag whose `role="none"`/`"presentation"` Chromium keeps (no focus and none
    of Chromium's own global attributes, `_UNDOES_NONE`): Chromium leaves it out of its tree."""
    e = explicit_role(v)
    if e in _PRESENTATIONAL and (not _conflict(v) or none_sticks(v)):
        return True
    return v.tag in _GENERIC_TAGS or "-" in v.tag


def _counted_through(v) -> bool:
    """`aria-v13`/`aria-v14`: an element this checker gives no role that Chromium's count of a
    set's items walks down through, whatever global ARIA attributes or focus it has: a `generic`
    (`_chromium_generic`) or, since `aria-v14`, a `<label>`, which Chromium's tree calls
    `LabelText` (`kLabelText`, on `AXNode::IsIgnoredContainerForOrderedSet()`'s list in
    `ax_node.cc`; recorded in `tests/wrapper_attrs_chromium.json`)."""
    return _chromium_generic(v) or v.tag == "label"


def _chromium_details(v, role: str | None) -> bool:
    """`aria-v15`: a `<details>` this checker reads as `group` that Chromium's tree gives its own
    raw role `kDetails`, which its count of a set's items walks down through (on
    `AXNode::IsIgnoredContainerForOrderedSet()`'s list in `ax_node.cc`): every one but a
    `<details>` whose own role attribute says `group` (`kGroup`). Recorded, by Chromium's raw role
    number, in `tests/wrapper_attrs_chromium.json`."""
    return v.tag == "details" and role == "group" and explicit_role(v) != "group"


def _owned_roles(n, ids: dict, required, taken: dict | None = None, demoted: list | None = None) -> list:
    """(element, role) for what a screen reader treats as this element's items: elements with
    no role and nothing focusable or global about them are looked through (with `taken`, their
    children are the ones Chromium gives them too, `aria-v8`, and an item Chromium reads as plain
    text has the role its tag gives it, `aria-v9`; such items are added to `demoted`). With
    `taken`, an element with no role that Chromium calls `generic` is looked through even with a
    global attribute or focus (`aria-v13`), and so is a `<label>` (`aria-v14`, `_counted_through`)
    and a `<details>` Chromium calls `kDetails` (`aria-v15`, `_chromium_details`)."""
    queue = collections.deque(_owned(n, ids, taken))
    seen: set[int] = set()
    out = []
    while queue:
        v = queue.popleft()
        if id(v) in seen:
            continue
        seen.add(id(v))
        if screen_hidden(v):
            if invisible(v):   # aria-v26: looked through, `visibility: visible` inside it is kept
                queue.extend(_elements(v) if taken is None else _owned(v, ids, taken))
            continue
        role = _ax_role(v, ids, taken)
        if demoted is not None and taken is not None and role != resolved_role(v, ids):
            demoted.append(v)
        if taken is not None and role is None and box_item(v, ids, taken):
            role = "listitem"   # aria-v28: a box `display` makes a list item counts as one
        flagged = any(a in _GLOBAL for a in v.attrs) or _focusable(v)
        if taken is not None and role is None and _counted_through(v):
            flagged = False   # aria-v13/v14: Chromium counts a set's items through any generic or <label>
        if taken is not None and _chromium_details(v, role):
            role, flagged = None, False   # aria-v15: and through a <details> (kDetails)
        if (role is None and not flagged) or (role in ("group", "rowgroup") and role in required):
            queue.extend(_elements(v) if taken is None else _owned(v, ids, taken))
        else:
            out.append((v, role))
    return out


# --- `aria-v9`: list items, options and tree items Chromium reads as plain text ---
# Chromium (`ax_object.cc`: `IsOrphanedListItem`, `IsOrphanedOption`, `IsOrphanedTreeItem`)
# keeps one of these roles only when the item's own aria-owns owner has one of the first roles,
# or the page as written puts it inside one: going up, it looks through elements with no role
# attribute that are a <div>, <span>, <slot> or custom element, through role="none" or
# "presentation" (and, for a tree item, other tree items), and stops at anything else. The tags
# count as containers too. Recorded in `tests/item_context_chromium.json`.
_ITEM_HOME = {"listitem": (("list", "group"), ("ul", "ol", "menu")),
              "option": (("listbox", "group"), ("select",)),
              "treeitem": (("tree", "group"), ())}
_WRAPPER_TAGS = frozenset({"div", "span", "slot"})


_CHROMIUM_SAME = {"directory": "list"}   # a deprecated role Chromium reads as another


def _first_valid_role(n) -> str | None:
    """The first word of `n`'s role Chromium knows (`known_word`), read as Chromium reads it
    (`directory` is a list), with no name rule: what Chromium's item check (`IsOrphanedListItem`
    and the rest) looks for on the elements around an item, so a `role="region list"` with no
    name is a region there, though the element itself is a list (`aria-v10`)."""
    for w in role_words(n):
        if known_word(w):
            return _CHROMIUM_SAME.get(w, w)
    return None


def _item_block(n, role: str):
    """(container, blocker) going up the page from item `n` the way Chromium does: the container
    that keeps its role (or None), and the element that stopped the walk first (or None)."""
    roles, tags = _ITEM_HOME[role]
    m = n.parent
    while m is not None and m.parent is not None:   # the parse root is no element
        raw = _attr(m, "role") or ""
        r = _first_valid_role(m) if raw else None
        if m.tag in tags or r in roles:
            return m, None
        if r in _PRESENTATIONAL or (role == "treeitem" and r == "treeitem"):
            m = m.parent
            continue
        if not raw and (m.tag in _WRAPPER_TAGS or "-" in m.tag):
            m = m.parent
            continue
        return None, m
    return None, None


def orphaned_item(n, ids: dict, taken: dict | None) -> bool:
    """`aria-v9`: True when `n` says role="listitem", "option" or "treeitem" and Chromium hands
    it on without that role, because neither its own aria-owns owner nor the page around it is
    the item's container (see `_ITEM_HOME`)."""
    role = explicit_role(n)
    if role not in _ITEM_HOME:
        return False
    return _orphaned_as(n, role, ids, taken)


def _orphaned_as(n, role: str, ids: dict, taken: dict | None) -> bool:
    """True when Chromium wouldn't keep item word `role` on `n` (see `orphaned_item`)."""
    owner = taken.get(id(n)) if taken else None
    if owner is not None and _CHROMIUM_SAME.get(resolved_role(owner, ids) or "", resolved_role(owner, ids)) \
            in _ITEM_HOME[role][0]:
        return False
    return _item_block(n, role)[0] is None


def fallback_after_orphan(v, ids: dict, taken: dict | None) -> str | None:
    """`aria-v10`: for an item Chromium doesn't keep (`orphaned_item`), the later word of its role
    it uses instead, or None when there's none (then the tag decides)."""
    return role_pick(v, ids, taken, after=explicit_role(v))


def _ax_role(v, ids: dict, taken: dict | None) -> str | None:
    """`resolved_role`, except that with `taken` (`aria-v9`) an item Chromium doesn't keep gets
    the next word of its role Chromium uses (`aria-v10`), or else the role its tag gives it."""
    if taken is not None and orphaned_item(v, ids, taken):
        w = fallback_after_orphan(v, ids, taken)
        if w is None or (w in _PRESENTATIONAL and _conflict(v)):
            r = _implicit_resolved(v, ids)
        else:
            r = w
        return None if r in _PRESENTATIONAL or r == "generic" else r
    return resolved_role(v, ids)


# `aria-v22`: roles Chromium 159 gives a tag where axe-core's table (`implicit_role`) gives none:
# every `<p>` is a `paragraph`, and every `<form>` a `form`, named or not (axe-core, and ARIA's
# own name rule, want a name for `form`). Recorded in `tests/tag_roles_chromium.json`.
# `aria-v23`: fourteen more tags Chromium 159 gives an ARIA role that axe-core's table doesn't,
# recorded in `tests/more_tag_roles_chromium.json`: `<del>` and `<s>` are a `deletion`, `<hgroup>`
# and `<address>` a `group`, and so on below. Tags Chromium gives only a word of its own (`Abbr`,
# `Figcaption`, `Legend`, `LabelText`, ...) aren't ARIA roles and aren't here.
_CHROMIUM_TAG_ROLES = {"p": "paragraph", "form": "form",
                       "blockquote": "blockquote", "caption": "caption", "code": "code",
                       "del": "deletion", "s": "deletion", "em": "emphasis", "hgroup": "group",
                       "address": "group", "ins": "insertion", "mark": "mark", "strong": "strong",
                       "sub": "subscript", "sup": "superscript", "time": "time"}


def _tag_decides(v, ids: dict, taken: dict | None) -> bool:
    """`aria-v22`: True when Chromium takes `v`'s role from its tag: no word of its role attribute
    is one Chromium uses (`role_pick`; `role="form"` or `"region"` with no name is passed over),
    or the word is `none`/`presentation` and focus or a global attribute undoes it (`_conflict`)
    without it sticking (`none_sticks`). With `taken`, a list item, option or tree item outside
    its container falls back the same way `_ax_role` does."""
    if taken is not None and orphaned_item(v, ids, taken):
        w = fallback_after_orphan(v, ids, taken)
    else:
        w = role_pick(v)
    if w is None:
        return True
    return w in _PRESENTATIONAL and _conflict(v) and not none_sticks(v)


def chromium_role(v, ids: dict, taken: dict | None) -> str | None:
    """The role Chromium's tree gives `v` (`_ax_role`, with `directory` read as `list`), or None
    when Chromium ignores it or calls it `generic`. `a11y_check`'s list rule (`list-v2`) reads
    roles through this. `aria-v22`: where the tag decides (`_tag_decides`), a `<p>` is a
    `paragraph` and a `<form>` a `form` with or without a name, as in Chromium 159; until 0.5.322
    both were read as no role (axe-core's reading), so `<p role="none" tabindex="-1">` and
    `<form role="none" aria-live="">` got no message though Chromium shows them. `aria-v23`: the
    same for the fourteen tags added to `_CHROMIUM_TAG_ROLES` in 0.5.324 (`<strong>` is `strong`,
    `<del>` a `deletion`, `<hgroup>` a `group`, ...)."""
    r = _ax_role(v, ids, taken)
    if r is None and v.tag in _CHROMIUM_TAG_ROLES and _tag_decides(v, ids, taken):
        return _CHROMIUM_TAG_ROLES[v.tag]
    if r is None and v.tag in _SVG_TAG_ROLES and in_svg(v) and _tag_decides(v, ids, taken):
        return svg_role(v, ids)   # aria-v25
    if r is None and box_item(v, ids, taken):
        return "listitem"   # aria-v28
    return None if r is None else _CHROMIUM_SAME.get(r, r)


# `aria-v28`: tags whose role Chromium 159 takes from the box when nothing else gives one, so a
# `display` that makes the box a list item (`list-item`, `inline list-item`, `inherit` from an
# `<li>`, ...) makes them a `listitem`, wherever they are. Recorded in
# `tests/list_item_box_chromium.json`. Every other tag HTML knows keeps its own answer: a role
# (`<p>` a `paragraph`, `<nav>` a `navigation`), a word of Chromium's own (`<label>`, `<abbr>`),
# or a `generic` Chromium gives on purpose (`<a>` with no `href`, a `<section>` with no name, a
# `<summary>` outside a `<details>`, an `<aside>` inside an `<article>` or `<nav>`). A tag HTML
# doesn't know (`<foo>`, a custom element) is read from the box, like a `<span>`.
_BOX_ITEM_TAGS = frozenset({
    "div", "span", "pre", "b", "i", "u", "q", "small", "big", "tt", "cite", "kbd", "samp", "var",
    "bdi", "bdo", "data", "font", "center", "strike", "nobr", "acronym", "applet", "basefont",
    "blink", "keygen", "listing", "marquee", "multicol", "noframes", "param", "picture",
    "plaintext", "rb", "rtc", "slot", "source", "track", "template", "xmp"})
# every tag HTML knows (`T.HTML_ELEMENTS`), the obsolete ones that aren't read from the box, and those
_KNOWN_TAGS = T.HTML_ELEMENTS | frozenset({"dir", "frame", "frameset", "image", "noembed"}) | _BOX_ITEM_TAGS


def box_item(v, ids: dict, taken: dict | None) -> bool:
    """`aria-v28`: True when Chromium calls `v` a `listitem` because `display` makes its box a list
    item (`box_display`, from `style` or a stylesheet) and nothing else gives it a role: its tag is
    one Chromium reads from the box (`_BOX_ITEM_TAGS`, or one HTML doesn't know) and the tag decides
    (`_tag_decides`: no role word Chromium uses, an unnamed `role="region"` or `"form"` passed over,
    a `role="none"` that focus or a global attribute undoes, a list item or option outside its
    container falling back). Unlike an `<li>` it needs no list around it. Not inside `<svg>`, and
    not an `<li>` (`aria-v16` reads those). Until 0.5.335 `<div style="display:list-item">` in a
    `<div role="list">` was read as no role, and the list got a false "announces it empty"."""
    t = v.tag
    if in_svg(v) or (t in _KNOWN_TAGS and t not in _BOX_ITEM_TAGS):
        return False
    if "list-item" not in box_display(v).split():
        return False
    return _tag_decides(v, ids, taken)


def _orphan_sentence(n, role: str, ids: dict, taken: dict | None) -> str:
    """Why Chromium reads item `n` as plain text (`aria-v9`): its owner isn't the container, a
    wrapper an aria-owns moved is what reaches the container, or a tag in the page sits between
    the item and its container."""
    homes, tags = _ITEM_HOME[role]
    a = "an" if role[0] in "aeiou" else "a"
    plain = f"so Chromium reads it as plain text, not {a} {role} (and the {homes[0]} doesn't count it)"
    instead = fallback_after_orphan(n, ids, taken)
    if instead is not None and instead not in _PRESENTATIONAL and instead != "generic":   # aria-v10
        plain = (f"so Chromium reads it as \"{instead}\", the next word in its role, not {a} {role} "
                 f"(and the {homes[0]} doesn't count it)")
    owner = taken.get(id(n)) if taken else None
    v, via = _ax_parent(n, taken), None
    while v is not None and resolved_role(v, ids) not in homes:
        if taken and id(v) in taken and via is None:
            via = v
        v = _ax_parent(v, taken)
    if v is not None and owner is not None:
        return (f"role=\"{role}\" is taken into <{v.tag}{_ident(v)}> by the aria-owns of "
                f"<{owner.tag}{_ident(owner)}>, which isn't the {_say(homes)} itself; Chromium counts an "
                f"aria-owns owner only when it is, {plain}; list the item's id in the aria-owns of "
                f"<{v.tag}{_ident(v)}> instead")
    if v is not None and via is not None:
        return (f"role=\"{role}\" reaches <{v.tag}{_ident(v)}> only through <{via.tag}{_ident(via)}>, which an "
                f"aria-owns moved there; Chromium looks for the {_say(homes)} in the page as written or in "
                f"the item's own aria-owns owner, {plain}; list the item's own id in that aria-owns, or "
                f"write it inside the {homes[0]} in the page")
    _home, block = _item_block(n, role)
    if block is not None and any(m.tag in tags or _first_valid_role(m) in homes for m in _ancestors(block)):
        return (f"role=\"{role}\" sits inside <{block.tag}{_ident(block)}>, and Chromium stops looking for "
                f"the {_say(homes)} there (it looks only through a plain <div> or <span> and role=\"none\"), "
                f"{plain}; make it a direct child, or wrap it only in a <div> or <span>")
    return (f"role=\"{role}\" has no {_say(homes)} around it in the page and isn't taken in by one through "
            f"its own aria-owns, {plain}")


def _say(roles) -> str:
    roles = list(roles)
    return " or ".join(f'"{r}"' for r in roles) if len(roles) < 3 else \
        ", ".join(f'"{r}"' for r in roles[:-1]) + f' or "{roles[-1]}"'


def children_problem(n, ids: dict, taken: dict | None = None) -> str | None:
    """Why the items inside a role that needs them are wrong (`aria-v2`), or None. With `taken`
    (from `owns_graph`), the items are the ones Chromium puts there (`aria-v8`)."""
    role = explicit_role(n, dpub=True)
    required = T.REQUIRED_OWNED.get(role or "")
    if not required:
        return None
    if taken is not None and id(n) in getattr(taken, "unsure", ()):
        return None
    demoted: list = []
    owned = _owned_roles(n, ids, required, taken, demoted)
    wrong = [(v, r) for v, r in owned if r not in required and role not in T.REQUIRED_CONTEXT.get(r or "", ())]
    if wrong:
        what = []
        for v, r in wrong[:3]:
            said = f'role "{r}"' if r else "no role"
            what.append(f"<{v.tag}{_ident(v)}> ({said})")
        more = f" and {len(wrong) - 3} more" if len(wrong) > 3 else ""
        return (f"role=\"{role}\" may only hold {_say(required)} items, but holds {', '.join(what)}{more}; "
                "screen readers lose count of the items (wrap other content in an item, or move it out)")
    if any(r in required for _v, r in owned):
        return None
    if (_attr(n, "aria-busy") or "").strip() == "true":
        return None
    if demoted:   # aria-v9: it holds items Chromium reads as plain text; each has its own message
        return None
    if dropped_items_problem(n, ids, taken):   # aria-v16: that message says why it's empty
        return None
    return (f"role=\"{role}\" holds no {_say(required)}, so a screen reader announces it empty "
            "(add them, or set aria-busy=\"true\" while a script fills it)")


def _ax_parent(v, taken: dict | None):
    """`aria-v8`: the element a screen reader finds `v` under: its `aria-owns` owner when one
    takes it (see `owns_graph`), else its parent in the page."""
    return taken.get(id(v), v.parent) if taken else v.parent


def _missing_context(start, own_role, ctx: list, include: bool, ids: dict,
                     taken: dict | None = None) -> list | None:
    """axe-core's `getMissingContext`: None when a fitting parent role is found going up (with
    `taken`, up the way Chromium's accessibility tree goes, `aria-v8`, and through a `<details>`
    Chromium calls `kDetails`, `aria-v15`: `AXNode::GetOrderedSet()` finds an item's set by
    walking up past every node `IsIgnoredContainerForOrderedSet()`)."""
    allows_group = "group" in ctx
    v = start if include else _ax_parent(start, taken)
    while v is not None:
        r = _ax_role(v, ids, taken)
        if taken is not None and _chromium_details(v, r):
            r = None   # aria-v15: Chromium's `GetOrderedSet()` walks up through a kDetails
        if r is None:
            v = _ax_parent(v, taken)
        elif r == "group" and allows_group:
            if own_role in _OWN_GROUP_ROLES:
                ctx.append(own_role)
            ctx = [c for c in ctx if c != "group"]
            v = _ax_parent(v, taken)
        elif r in ctx:
            return None
        else:
            return ctx
    return ctx


def parent_problem(n, ids: dict, owners: dict, taken: dict | None = None) -> str | None:
    """Why a role that must sit inside another doesn't (`aria-v2`), or None. With `taken` (from
    `owns_graph`, `aria-v8`), the parents are the ones Chromium gives it: an `aria-owns` owner
    that takes it (or anything around it) instead of its place in the page, and a hidden,
    second or looping owner doesn't count (`owners` is then not used)."""
    role = explicit_role(n)
    ctx = T.REQUIRED_CONTEXT.get(role or "")
    if not ctx:
        return None
    if taken is not None and _in_doubt(n, taken):
        return None
    missing = _missing_context(n, role, list(ctx), False, ids, taken)
    if missing is not None and taken is not None:
        said = _context_sentence(role, missing)
        if role in _ITEM_HOME and orphaned_item(n, ids, taken):   # aria-v10: what Chromium uses instead
            instead = fallback_after_orphan(n, ids, taken)
            if instead is not None and instead not in _PRESENTATIONAL and instead != "generic":
                said += f" (Chromium reads it as \"{instead}\", the next word in its role)"
        return said
    if taken is not None:   # aria-v9: in its container, but Chromium may still not count it
        return _orphan_sentence(n, role, ids, taken) if orphaned_item(n, ids, taken) else None
    if missing is None:
        return None
    m = n
    while m is not None:  # an aria-owns pointing at it, or at anything around it, counts too
        i = _attr(m, "id")
        o = owners.get(i) if i else None
        if o is not None:
            missing = _missing_context(o, explicit_role(o), missing, True, ids)
            if missing is None:
                return None
        m = m.parent
    return _context_sentence(role, missing)


def _in_doubt(n, taken: dict) -> bool:
    """`aria-v8`: `n`, or anything a screen reader finds it under, is left in doubt by a broken
    `aria-owns` rule (see `Owned`)."""
    unsure = getattr(taken, "unsure", None)
    if not unsure:
        return False
    v, seen = n, set()
    while v is not None and id(v) not in seen:
        if id(v) in unsure:
            return True
        seen.add(id(v))
        v = _ax_parent(v, taken)
    return False


def _context_sentence(role: str, missing: list) -> str:
    return (f"role=\"{role}\" must sit inside {_say(dict.fromkeys(missing))}; on its own, a screen "
            "reader can't tell what it belongs to")


# --- `aria-v3`: numbers that must agree (a value inside its range, an item inside its set) ---

# roles whose number a screen reader reads out, and the lowest/highest value Chromium 159 gives
# each one when the page doesn't write aria-valuemin/aria-valuemax (a spinbutton has none: its
# range is open until the page sets one); recorded in `tests/aria_range_chromium.json`
RANGE_DEFAULTS = {"slider": (0.0, 100.0), "scrollbar": (0.0, 100.0), "progressbar": (0.0, 100.0),
                  "meter": (0.0, 100.0), "separator": (0.0, 100.0), "spinbutton": (None, None)}
# elements whose own HTML range (`min`/`max`/`value`) is what the browser reads instead
_NATIVE_RANGE = frozenset({"input", "progress", "meter"})


def _number(n, name: str) -> float | None:
    """The attribute as a number, or None when it's missing or not a valid value (`aria-v1`
    already names a bad one, and a browser then reads the attribute as not written)."""
    v = _attr(n, name)
    if v is None or check_value(name, v) is not None or v.strip(_SPACE) == "":
        return None
    return float(v)


def _shown(x: float) -> str:
    return str(int(x)) if abs(x) < 1e15 and x == int(x) else repr(x)


def range_problems(n) -> list[str]:
    """`aria-v3`: why the numbers on one element can't all be true, as sentences, or []."""
    out = []
    role = explicit_role(n)
    if role in RANGE_DEFAULTS and n.tag not in _NATIVE_RANGE and (role != "separator" or _focusable(n)):
        dmin, dmax = RANGE_DEFAULTS[role]
        wmin, wmax = _number(n, "aria-valuemin"), _number(n, "aria-valuemax")
        lo = wmin if wmin is not None else dmin
        hi = wmax if wmax is not None else dmax

        def said(x, name, written):
            return f"{name}={_shown(x)}" if written is not None else \
                f"{_shown(x)} (role \"{role}\"'s default, since there's no {name})"

        now = _number(n, "aria-valuenow")
        if lo is not None and hi is not None and hi < lo:
            out.append(f"role=\"{role}\": the highest value, {said(hi, 'aria-valuemax', wmax)}, is below the "
                       f"lowest, {said(lo, 'aria-valuemin', wmin)}, so no value can fit (swap them, or write "
                       "the one that's missing)")
        elif now is not None and ((lo is not None and now < lo) or (hi is not None and now > hi)):
            edge, name, written, word = (lo, "aria-valuemin", wmin, "below the lowest") \
                if lo is not None and now < lo else (hi, "aria-valuemax", wmax, "above the highest")
            out.append(f"role=\"{role}\": aria-valuenow={_shown(now)} is {word} value, "
                       f"{said(edge, name, written)}; Chromium hands screen readers {_shown(edge)} instead "
                       "(fix the number or the range)")
    pos, size = _number(n, "aria-posinset"), _number(n, "aria-setsize")
    if pos is not None and size is not None and size != -1 and pos > size:
        out.append(f"aria-posinset={_shown(pos)} is past the end of a set of aria-setsize={_shown(size)}, "
                   "so a screen reader would say \"item "
                   f"{_shown(pos)} of {_shown(size)}\" (use aria-setsize=\"-1\" when the size isn't known)")
    return out


# --- `aria-v4`: a table's row and column numbers against its own counts ---

_TABLES = frozenset({"table", "grid", "treegrid"})
_CELLS = frozenset({"cell", "gridcell", "columnheader", "rowheader"})
_THROUGH = frozenset({None, "rowgroup", "group"})  # looked through between a table and its rows


class Owned(dict):
    """`owns_graph`'s map, {id(element): the element whose `aria-owns` takes it}, plus `unsure`
    (`aria-v8`): ids of the elements a broken rule leaves in doubt, where Chromium's choice can't
    be read off the page: an element with two owners or in a loop, its owners, and the element
    it's written in. The role checks don't guess there; the rule break is the one message."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.unsure: set[int] = set()


def owns_graph(nodes, ids: dict) -> tuple[dict, list[str]]:
    """`aria-v7`: ({id(element): the element whose `aria-owns` takes it}, [problems]).

    ARIA 1.2 lets an element have one owner and no loops; within that, this is what Chromium
    does (checked against `tests/aria_owns_chromium.json`): ids that name nothing and repeats
    in one list are skipped, an owner that isn't drawn (`hidden`, `display:none`, on it or
    around it) takes nothing, and everything else moves under its owner. Where a page breaks
    the rules Chromium's choice depends on more than the page shows (the record has it
    sometimes keeping the first owner and sometimes a later one, and breaking a loop at either
    end), so neither the contested element nor anything in a loop is moved here, and each is
    named instead."""
    lists = []
    count: collections.Counter = collections.Counter()
    for o in nodes:
        targets = [ids[r] for r in dict.fromkeys(_tokens(_attr(o, "aria-owns"))) if r in ids]
        if targets:
            lists.append((o, targets))
            count.update(id(m) for m in targets)
    owners_of: dict = collections.defaultdict(list)
    for o, targets in lists:
        for m in targets:
            owners_of[id(m)].append(o)
    problems: list[str] = []
    told: set[int] = set()
    taken = Owned()
    elem: dict = {}

    def doubt(m, *who):
        taken.unsure.update(id(x) for x in (m, m.parent, *who) if x is not None)
    for o, targets in lists:
        drawn = _laid_out(o, None)
        for m in targets:
            if count[id(m)] > 1:
                if id(m) not in told:
                    told.add(id(m))
                    who = owners_of[id(m)]
                    names = " and ".join(f"<{w.tag}{_ident(w)}>" for w in who[:3]) + \
                        (f" and {len(who) - 3} more" if len(who) > 3 else "")
                    doubt(m, *who)
                    problems.append(f"<{m.tag}{_ident(m)}> is in the aria-owns of {len(who)} elements ({names}); "
                                    "ARIA 1.2 allows one owner, and browsers don't agree which one wins (Chromium "
                                    "doesn't always keep the first), so list it in only one")
                continue
            if m is o:
                problems.append(f"<{o.tag}{_ident(o)}>: aria-owns lists this element itself; a browser ignores "
                                "that (take its id out of the list)")
                continue
            if any(x is m for x in _ancestors(o)):
                # aria-v8: Chromium ignores this by where the page writes the two, even once
                # another aria-owns has moved the owner away (tests/owned_roles_chromium.json)
                problems.append(f"<{o.tag}{_ident(o)}>: aria-owns lists <{m.tag}{_ident(m)}>, which holds this "
                                "element in the page; a browser ignores that (take its id out of the list)")
                continue
            if drawn:
                taken[id(m)] = o
                elem[id(m)] = m
    looped: list = []
    for k, m in elem.items():   # a loop: walking up from the owner, moves included, reaches the element
        v, seen = taken[k], set()
        while v is not None and id(v) not in seen:
            if v is m:
                looped.append(m)
                break
            seen.add(id(v))
            v = taken.get(id(v), v.parent)
    for m in looped:
        o = taken[id(m)]
        problems.append(f"<{o.tag}{_ident(o)}>: aria-owns takes <{m.tag}{_ident(m)}>, which already holds this "
                        "element (in the page, or through another aria-owns), so the two make a loop and browsers "
                        "drop one end of it (move the element in the page instead)")
    for m in looped:
        doubt(m, taken.pop(id(m), None))
    return taken, problems


def claims(nodes, ids: dict) -> dict:
    """`aria-v7`: {id(element): the element whose `aria-owns` takes it} (see `owns_graph`)."""
    return owns_graph(nodes, ids)[0]


def _ax_kids(n, ids: dict | None, taken: dict | None) -> list:
    """`aria-v7`: `n`'s element children the way Chromium's accessibility tree has them: the ones
    an `aria-owns` takes away left out, then the ones `n`'s own `aria-owns` takes, in its order
    (a child of `n` it lists moves to the end). `taken` is `claims(...)`; without it, the page's
    children as written."""
    if not taken:
        return _elements(n)
    ids = ids or {}
    kids = [k for k in _elements(n) if id(k) not in taken]
    for r in dict.fromkeys(_tokens(_attr(n, "aria-owns"))):
        m = ids.get(r)
        if m is not None and taken.get(id(m)) is n:
            kids.append(m)
    return kids


def _native_cell(cell) -> bool:
    """A `<td>`/`<th>`: a cell of a native table, where ARIA 1.2 says browsers "MUST ignore"
    `aria-colspan`/`aria-rowspan` and use the HTML `colspan`/`rowspan` instead."""
    return cell.tag in ("td", "th")


def _html_colspan(cell) -> int:
    """A `<td>`/`<th>`'s `colspan` read the way HTML does: digits, at least 1, at most 1000;
    missing or not a number means 1."""
    m = re.match(r"[ \t\n\f\r]*\+?([0-9]+)", _attr(cell, "colspan") or "")
    return max(1, min(1000, int(m.group(1)))) if m else 1


def _html_rowspan(cell) -> int:
    """A `<td>`/`<th>`'s `rowspan` read the way HTML does: digits, 0 (the rest of the row group)
    up to 65534; missing or not a number means 1."""
    m = re.match(r"[ \t\n\f\r]*\+?([0-9]+)", _attr(cell, "rowspan") or "")
    return min(65534, int(m.group(1))) if m else 1


def _span(cell) -> float:
    """How many columns a cell covers, as a browser reads it: a `<td>`/`<th>`'s own `colspan`
    (its `aria-colspan` is ignored, ARIA 1.2), else `aria-colspan`, else 1."""
    if _native_cell(cell):
        return _html_colspan(cell)
    s = _number(cell, "aria-colspan")
    return s if s is not None and s >= 1 else 1


def _rowspan(cell) -> float:
    """How many rows a cell covers, the same way (`0` means the rest of its row group)."""
    if _native_cell(cell):
        return _html_rowspan(cell)
    s = _number(cell, "aria-rowspan")
    return s if s is not None and s >= 0 else 1


def span_problems(cell) -> list[str]:
    """`aria-v5`: an `aria-colspan`/`aria-rowspan` on a `<td>`/`<th>` that says something other
    than its HTML `colspan`/`rowspan`. ARIA 1.2: on a native table cell, authors SHOULD use the
    HTML attribute, and browsers MUST ignore the ARIA one, so a screen reader is told the
    HTML number and the ARIA one never reaches it."""
    if not _native_cell(cell):
        return []
    out = []
    for aria, html, got in (("aria-colspan", "colspan", _html_colspan(cell)),
                            ("aria-rowspan", "rowspan", _html_rowspan(cell))):
        said = _number(cell, aria)
        if said is not None and said != got:
            how = f"{html}={_shown(got)}" if _attr(cell, html) is not None else f"no {html}, so {_shown(got)}"
            out.append(f"{aria}={_shown(said)} on a <{cell.tag}> is ignored (ARIA 1.2: browsers use the HTML "
                       f"attribute on a native table cell), and this cell has {how}; a screen reader is told "
                       f"{_shown(got)}, so write {html}=\"{_shown(said)}\" instead")
    return out


def table_parts(n, ids: dict | None = None, taken: dict | None = None) -> list[tuple]:
    """The rows of one table, grid or treegrid, in reading order, as (row, [cells]): looking down
    through elements with no role, `rowgroup` and `group`, and stopping at a table inside it
    (that one has rows of its own) and at anything else with a role. With `taken` (from
    `claims`), `aria-owns` moves rows and cells the way Chromium does (`aria-v7`, `_ax_kids`)."""
    rows: list[tuple] = []
    stack = list(reversed(_ax_kids(n, ids, taken)))
    while stack:
        v = stack.pop()
        r = resolved_role(v, ids)
        if r == "row":
            cells, inner = [], list(reversed(_ax_kids(v, ids, taken)))
            while inner:
                c = inner.pop()
                cr = resolved_role(c, ids)
                if cr in _CELLS:
                    cells.append(c)
                elif cr in (None, "group"):
                    inner.extend(reversed(_ax_kids(c, ids, taken)))
            rows.append((v, cells))
        elif r in _THROUGH:
            stack.extend(reversed(_ax_kids(v, ids, taken)))
    return rows


def _row_colindex_problems(row, row_ci, cells, cc, what, width_told) -> list[tuple]:
    """`aria-v5`: `aria-colindex` on a row (ARIA 1.2 allows it there, meaning the row's cells
    sit in columns `row_ci`, `row_ci + 1`, ... with no gaps). The spec lets a row carry it only
    when none of the row's cells spans more than one row or column; otherwise authors SHOULD
    put it on each cell. Like every column number it can't be past `aria-colcount`; its cells,
    counted from it, can't run past it either (cells that carry their own `aria-colindex` only
    sit further right, so counting from the row never fails a table that's right)."""
    out: list[tuple] = []
    shown = [c for c in cells if not screen_hidden(c)]
    if cc is not None and row_ci > cc:
        out.append((row, f"aria-colindex={_shown(row_ci)} on this row is past the end of its {what}'s "
                         f"aria-colcount={_shown(cc)}, so the row and the table can't both be right"))
    elif cc is not None and not width_told and shown:
        last = row_ci + sum(_span(c) for c in shown) - 1
        if last > cc:
            out.append((row, f"this row's aria-colindex={_shown(row_ci)} puts its cells in columns {_shown(row_ci)} "
                             f"to {_shown(last)}, past its {what}'s aria-colcount={_shown(cc)}"))
    wide = next((c for c in shown if _span(c) != 1 or _rowspan(c) != 1), None)
    if wide is not None:
        out.append((row, f"aria-colindex is on this row, but its <{wide.tag}{_ident(wide)}> spans more than one "
                         f"{'column' if _span(wide) != 1 else 'row'}; ARIA 1.2 allows aria-colindex on a row only when "
                         "no cell in it spans, so put aria-colindex on each cell instead (a cell after a span "
                         "can't be numbered from the row's)"))
    return out


_GROUPS = ("thead", "tbody", "tfoot")


def _laid_out(n, stop) -> bool:
    """False when `n`, or anything between it and `stop`, takes no part in a table's layout
    (the `hidden` attribute or `display:none`): a browser doesn't place it at all, so it holds
    no columns. `aria-hidden` cells are still laid out (they're only kept from screen readers)."""
    m = n
    while m is not None and m is not stop:
        if not_drawn(m):   # aria-v24: the same reading `screen_hidden` uses
            return False
        m = m.parent
    return True


def _row_group(n, row):
    """The `<thead>`/`<tbody>`/`<tfoot>` a native `<tr>` sits in, `n` itself for a `<tr>` straight
    in the table (a browser wraps each run of those in a `<tbody>` of its own), or None when the
    row isn't placed by HTML's table model as far as this can tell (not a `<tr>`, or something
    else between it and the table)."""
    if row.tag != "tr" or row.parent is None:
        return None
    if row.parent is n:
        return n
    if row.parent.tag in _GROUPS and row.parent.parent is n:
        return row.parent
    return None


def _after_tr(n) -> set:
    """The ids of the `<tr>` straight in a `<table>` that follow another one (scripts and templates
    between them don't count): a browser puts both in the same `<tbody>`. After anything else
    (a `<tbody>`, a `<caption>`, ...) it starts a new one."""
    out, prev = set(), None
    for c in _elements(n):
        if c.tag in ("script", "template"):
            continue
        if c.tag == "tr" and prev == "tr":
            out.add(id(c))
        prev = c.tag
    return out


def row_widths(n, rows: list[tuple], keep: dict | None = None) -> dict:
    """`aria-v6`: for a native `<table>`, {id(row): how many columns screen-reader-visible cells cover
    in it}, counting cells from rows above whose `rowspan` reaches down into it. Cells are placed
    the way HTML's table model does: each in the first free column of its row, a `rowspan`
    holding columns in the rows below it up to the end of its row group (`0` meaning all of
    them), never past it. Rows and cells a browser doesn't lay out (`hidden`, `display:none`)
    hold nothing; `aria-hidden` ones hold columns but aren't counted. Rows this can't place
    (see `_row_group`) aren't in the result. `keep` (`aria-v7`): when given, {id(cell): id(row)} for
    the cells a screen reader finds in each row once `aria-owns` has moved things; a cell is then
    counted only in the row it's still read in (a cell moved away still holds its place on
    screen, but no longer counts toward the row it left)."""
    if n.tag != "table":
        return {}
    groups: list[list[tuple]] = []
    last = object()
    joined = _after_tr(n)
    for row, cells in rows:
        g = _row_group(n, row)
        if g is None:
            continue
        if g is not last or g is n and id(row) not in joined:
            groups.append([])
        last = g
        if _laid_out(row, n):
            groups[-1].append((row, cells))
    out: dict = {}
    for grp in groups:
        held: list[list[tuple]] = [[] for _ in grp]   # per row: (first column, past the last, shown?)
        for y, (row, cells) in enumerate(grp):
            x, above, i = 0, sorted(held[y]), 0
            counted = {id(c) for c in cells if keep is None or keep.get(id(c)) == id(row)}
            for c in _laid_out_cells(row):
                # HTML: "while the slot is covered by a cell, increase x" (spans from above, by start)
                while i < len(above) and above[i][0] <= x:
                    x, i = max(x, above[i][1]), i + 1
                rs, w = _html_rowspan(c), _html_colspan(c)
                down = len(grp) - y if rs == 0 else min(rs, len(grp) - y)
                shown = id(c) in counted and not screen_hidden(c)
                for dy in range(down):
                    held[y + dy].append((x, x + w, shown))
                x += w
            out[id(row)] = _covered([(a, b) for a, b, shown in held[y] if shown])
    return out


def _laid_out_cells(row) -> list:
    """The `<td>`/`<th>` a browser places in a `<tr>`, in order, whatever their role. Looks down
    through other elements, because an HTML parser moves those out of the table and puts the
    cells inside them straight into the row (`<tr><div><td>` becomes `<div></div>` before the
    table and `<tr><td>`); stops at another row or table. Cells with `hidden` or `display:none`
    aren't placed at all."""
    out, stack = [], list(reversed(_elements(row)))
    while stack:
        v = stack.pop()
        if v.tag in ("td", "th"):
            if _laid_out(v, v.parent):   # the cell itself: the parser takes it out of what held it
                out.append(v)
        elif v.tag not in ("tr", "table"):
            stack.extend(reversed(_elements(v)))
    return out


def _covered(spans: list[tuple]) -> int:
    """How many columns a set of (first, past the last) spans covers, overlaps counted once."""
    total, end = 0, None
    for a, b in sorted(spans):
        if end is None or a >= end:
            total, end = total + b - a, b
        elif b > end:
            total, end = total + b - end, b
    return total


def table_problems(n, ids: dict | None = None, taken: dict | None = None) -> list[tuple]:
    """`aria-v4`: (element, sentence) for every row or column number in one table, grid or
    treegrid that can't be true, or []. ARIA 1.2 says `aria-rowcount`/`aria-colcount` give the
    full table's size (`-1` when it isn't known), and `aria-rowindex`/`aria-colindex` an item's
    place in it: at least 1, no more than that size, and going up down the rows (across a row's
    cells). With `taken` (from `claims`), rows and cells moved by `aria-owns` are where Chromium
    puts them (`aria-v7`)."""
    role = resolved_role(n, ids)
    if role not in _TABLES:
        return []
    what = f'role="{role}"' if explicit_role(n) else f"<{n.tag}>"
    rows = table_parts(n, ids, taken)
    rc, cc = _number(n, "aria-rowcount"), _number(n, "aria-colcount")
    rc = None if rc is None or rc < 0 else rc
    cc = None if cc is None or cc < 0 else cc
    out: list[tuple] = []
    if rc is not None:
        shown = [r for r, _c in rows if not screen_hidden(r)]
        if len(shown) > rc:
            out.append((n, f"{what} says aria-rowcount={_shown(rc)}, but {len(shown)} rows are on the page; the count "
                           "is the full table's, so it can't be smaller than the rows already there (write "
                           "the full count, or -1 if it isn't known)"))
    widths: dict = {}
    if cc is not None:
        # aria-v7: HTML lays rows out where the page writes them, whatever aria-owns says, so the
        # columns held from above are measured on the rows as written, counting only the cells
        # still in this table; a row moved in from elsewhere is measured by its own cells.
        laid = table_parts(n, ids) if taken else rows
        widths = row_widths(n, laid, keep={id(c): id(r) for r, cs in rows for c in cs} if taken else None)
    prev_row = None
    for row, cells in rows:
        ri = _number(row, "aria-rowindex")
        if ri is not None:
            if rc is not None and ri > rc:
                out.append((row, f"aria-rowindex={_shown(ri)} is past the end of its {what}'s aria-rowcount={_shown(rc)}, "
                                 "so the row and the table can't both be right"))
            if prev_row is not None and ri <= prev_row:
                why = ("a screen reader reads them in order, and aria-owns moves this row here" if taken and id(row) in taken
                       else "a screen reader reads them in page order")
                out.append((row, f"aria-rowindex={_shown(ri)} comes after a row with aria-rowindex={_shown(prev_row)}; "
                                 f"row numbers must go up down the table ({why})"))
            prev_row = ri if prev_row is None else max(prev_row, ri)
        width_told = False
        if cc is not None:
            shown_cells = [c for c in cells if not screen_hidden(c)]
            own = sum(_span(c) for c in shown_cells)
            width = max(own, widths.get(id(row), 0))
            if width > cc and not screen_hidden(row):
                width_told = True
                held = width - own
                above = (f" ({_shown(held)} of them held by a cell from a row above whose rowspan reaches down into "
                         "this one)") if held > 0 else ""
                out.append((row, f"this row's cells cover {_shown(width)} columns{above}, but its {what} says "
                                 f"aria-colcount={_shown(cc)}; the count is the full table's width (write the full "
                                 "count, or -1 if it isn't known)"))
        row_ci = _number(row, "aria-colindex")
        if row_ci is not None and not screen_hidden(row):
            out.extend(_row_colindex_problems(row, row_ci, cells, cc, what, width_told=width_told))
        prev_col = None
        # aria-v6, after Chromium's ax_table_info.cc: a cell's column is the larger of the number it (or,
        # for a row's first cell, its row) writes and the column the cells before it reach. `chrome` is
        # that count; `running` is the same count leaving out cells already named here, so one wrong
        # number is named once rather than moving every cell after it.
        running = chrome = 1
        first = True
        for c in cells:
            out.extend((c, why) for why in span_problems(c))
            cri = _number(c, "aria-rowindex")
            if cri is not None:
                if rc is not None and cri > rc:
                    out.append((c, f"aria-rowindex={_shown(cri)} is past the end of its {what}'s aria-rowcount={_shown(rc)}"))
                elif ri is not None and cri != ri:
                    out.append((c, f"aria-rowindex={_shown(cri)} on a cell in a row with aria-rowindex={_shown(ri)}; "
                                   "a cell starts in the row that holds it (ARIA 1.2: a cell spanning rows takes "
                                   "the number where its span starts), so the two must be the same"))
            ci = _number(c, "aria-colindex")
            floor = said = None
            if not screen_hidden(c):
                written = ci if ci is not None else (row_ci if first else None)
                floor, first = running, False
                said = max(written or 0, chrome)
                chrome = said + _span(c)
                if ci is None:
                    running = max(written or 0, running) + _span(c)
            if ci is None:
                continue
            told = len(out)
            if row_ci is not None and ci < row_ci:
                out.append((c, f"aria-colindex={_shown(ci)} is before its row's aria-colindex={_shown(row_ci)}; "
                               "the row's number is the column its first cell sits in"))
            if cc is not None:
                last = ci + _span(c) - 1
                if ci > cc:
                    out.append((c, f"aria-colindex={_shown(ci)} is past the end of its {what}'s aria-colcount={_shown(cc)}, "
                                   "so the cell and the table can't both be right"))
                elif last > cc:
                    out.append((c, f"aria-colindex={_shown(ci)} with a span of {_shown(_span(c))} reaches column "
                                   f"{_shown(last)}, past its {what}'s aria-colcount={_shown(cc)}"))
            misplaced = row_ci is not None and ci < row_ci
            if prev_col is not None and ci <= prev_col:
                misplaced = True
                moved = " (aria-owns moves this cell here)" if taken and id(c) in taken else ""
                out.append((c, f"aria-colindex={_shown(ci)} comes after a cell with aria-colindex={_shown(prev_col)} "
                               f"in the same row; column numbers must go up across a row{moved}"))
            elif floor is not None and ci < floor and not any(m is c for m, _w in out[told:]):
                misplaced = True
                out.append((c, f"aria-colindex={_shown(ci)} is left of where this cell sits: the cells before it in "
                               f"this row, with their spans, already reach column {_shown(floor - 1)}, so Chromium hands "
                               f"screen readers {_shown(said)} instead (renumber the cells, or leave this number out)"))
            if floor is not None and not misplaced:
                running = max(ci, running) + _span(c)
            prev_col = ci if prev_col is None else max(prev_col, ci)
    return out


def index(nodes) -> tuple[dict, dict]:
    """(id -> first element with it, id -> first element whose aria-owns lists it)."""
    ids: dict = {}
    owners: dict = {}
    for n in nodes:
        i = _attr(n, "id")
        if i and i not in ids:
            ids[i] = n
        for t in _tokens(_attr(n, "aria-owns")):
            owners.setdefault(t, n)
    return ids, owners


def check_structure(n, ids: dict, owners: dict, taken: dict | None = None) -> list[str]:
    """`aria-v2`, `aria-v8`, `aria-v9`: the roles around and inside one element; `aria-v3`: its numbers; `aria-v4` to `aria-v7`: a
    table's row and column numbers and spans (named on the row or cell that holds them)."""
    out = []
    where = f"<{n.tag}{_ident(n)}>"
    for why in (parent_problem(n, ids, owners, taken), children_problem(n, ids, taken),
                dropped_items_problem(n, ids, taken)):
        if why:
            out.append(f"{where}: {why}")
    out.extend(f"{where}: {why}" for why in range_problems(n))
    if n.tag == "table" or "role" in n.attrs:
        out.extend(f"<{m.tag}{_ident(m)}>: {why}" for m, why in table_problems(n, ids, taken))
    return out


def check_nodes(nodes) -> list[str]:
    """Check every element: `nodes` have `.tag`, `.attrs` (value None for a bare attribute),
    `.parent` and `.children` (elements or strings), like `app.a11y_check.Node`."""
    nodes = list(nodes)
    ids, owners = index(nodes)
    taken, out = owns_graph(nodes, ids)
    for n in nodes:
        out.extend(check_element(n, ids))
        out.extend(check_structure(n, ids, owners, taken))
    return out


def check_page_sheets(doc, rules) -> list[str]:
    """`aria-v27`: `check_nodes` on a parsed page (`a11y_check.parse_html`) with its stylesheet
    `rules` applied at each of `a11y_check.SHEET_WIDTHS` in turn (a phone menu is hidden at one
    width and shown at the other); each finding once, marked with its width when only one width
    has it. The page is left with no sheet values on it."""
    from app import a11y_check
    nodes = list(doc.root.walk())[1:]
    runs = []
    for w, h in a11y_check.SHEET_WIDTHS:
        a11y_check.apply_sheets(doc.root, rules, w, h)
        runs.append((w, check_nodes(nodes)))
    a11y_check.apply_sheets(doc.root, [], *a11y_check.SHEET_WIDTHS[0])   # leave no sheet values behind
    out: list[str] = []
    for w, found in runs:
        for f in found:
            g = f if all(f in other for _, other in runs) else f"{f} (at {w} px wide)"
            if g not in out:
                out.append(g)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.aria_check",
                                 description="Check every ARIA attribute and role in HTML pages (aria-v1, aria-v2, aria-v3, aria-v4, aria-v5, aria-v6, aria-v7, aria-v8, aria-v9, aria-v10, aria-v11, aria-v12, aria-v13, aria-v14, aria-v15, aria-v16, aria-v17, aria-v18, aria-v19, aria-v20, aria-v21, aria-v22, aria-v23, aria-v24, aria-v25, aria-v26, aria-v27, aria-v28), with each page's <style>s and local stylesheets read at a laptop and a phone width.")
    ap.add_argument("pages", nargs="+", type=Path, help="HTML files to check")
    args = ap.parse_args(argv)
    from app.a11y_check import page_sheet_rules, parse_html
    bad = 0
    for page in args.pages:
        try:
            text = page.read_text(encoding="utf-8", errors="replace")
            doc = parse_html(text)
            # aria-v27: a stylesheet's `/assets/x.css` is read from the page's own folder
            rules, missing = page_sheet_rules(page.parent, page.name, doc)
        except OSError as e:
            print(f"{page}: can't read it ({e.strerror or e})", file=sys.stderr)
            return 2
        for href in missing:
            print(screen.say(f"{page}: stylesheet {href!r} isn't a local file, not read",
                             screen.MAX_SCREEN_LINE_CHARS), file=sys.stderr)
        problems = check_page_sheets(doc, rules)
        for p in problems:   # findings quote page text: printed safe for a terminal (`charref-v1`)
            print(screen.say(f"{page}: {p}", screen.MAX_SCREEN_LINE_CHARS))
        bad += len(problems)
        if not problems:
            print(f"{page}: ok")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
