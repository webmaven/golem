---
name: chameleon-zpt
description: >-
  Guides authoring, editing, and debugging Chameleon ZPT (Page Templates) used
  for rendering to HTML in `.html` and `.pt` theme/plugin templates with TAL
  and METAL directives. Use whenever creating or modifying Golem HTML/ZPT
  templates, troubleshooting Chameleon `NameError` or expression evaluation bugs,
  or working with `tal:define`, `tal:repeat`, `tal:condition`, and `tal:attributes`.
---

# Chameleon ZPT Authoring & Debugging

## TAL Attribute Evaluation Order (Critical)

On a single XML/HTML element, Chameleon evaluates TAL attributes in strict specification order—**not** left-to-right in source order:

1. `tal:define`
2. `tal:condition`
3. `tal:repeat`
4. `tal:content` / `tal:replace`
5. `tal:attributes`
6. `tal:omit-tag`

### Common Pitfall: `tal:define` + `tal:repeat` on the Same Element

Because `tal:define` runs **before** `tal:repeat`, referencing the loop variable in a `tal:define` on the same element raises a `NameError` at render time:

```xml
<!-- BROKEN: `crumb` is not bound yet when `tal:define` runs -->
<li tal:repeat="crumb crumbs"
    tal:define="url python: crumb.get('url')">
```

**Fix:** Place loop-dependent `tal:define` on a child `<tal:block>` inside the repeated element:

```xml
<!-- CORRECT: `<tal:block>` evaluates inside each iteration -->
<li tal:repeat="crumb crumbs">
    <tal:block tal:define="url python: crumb.get('url')">
        <a tal:condition="url" tal:attributes="href url">${crumb.title}</a>
        <span tal:condition="not: url">${crumb.title}</span>
    </tal:block>
</li>
```

## Guarding Optional / Nullable Values

- **Conditional links:** Never render `<a tal:attributes="href val">` when `val` may be `None` or `""` without guarding the `<a>` via `tal:condition="val"` (or `python: not is_curr and val`) and rendering a fallback `<span>`.
- **Dict vs. object entries:** When a context sequence may contain either dicts or duck-typed objects, read attributes defensively:
  `python: item.get('key') if isinstance(item, dict) else getattr(item, 'key', None)`.
- **Optional top-level context variables:** Use pipe fallbacks in `tal:define` (e.g., `tal:define="crumbs breadcrumbs | nothing"`) so templates degrade cleanly when a plugin is disabled.

## Validation

Always render the modified `.html` or `.pt` template against real context data (including `None`/empty edge cases) via the project's template compiler or `pytest` integration test; Chameleon compiles expressions lazily on render, so static file inspection alone will miss `tal:define`/`tal:repeat` ordering errors.
