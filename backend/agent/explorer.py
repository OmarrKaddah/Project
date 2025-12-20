from __future__ import annotations

import json
import re

from backend.models.page_model import PageElement, PageModel

_SAFE_ID_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_-]*$")

INTERACTIVE_SELECTOR = (
    "input, button, select, textarea, a, "
    "[role='button'], [role='link'], "
    "[tabindex]:not([tabindex='-1'])"
)

ELEMENT_INFO_JS = r"""
(el) => {
  const cssEscape = (s) => {
    if (window.CSS && CSS.escape) return CSS.escape(s);
    return String(s).replace(/[^a-zA-Z0-9_-]/g, (c) => `\\${c}`);
  };

  const cssPath = (node) => {
    if (!node || node.nodeType !== 1) return null;
    if (node.id) return `#${cssEscape(node.id)}`;
    const parts = [];
    while (node && node.nodeType === 1) {
      const tag = node.tagName.toLowerCase();
      if (tag === "html") {
        parts.unshift("html");
        break;
      }
      if (node.id) {
        parts.unshift(`#${cssEscape(node.id)}`);
        break;
      }
      let part = tag;
      const parent = node.parentElement;
      if (parent) {
        const siblings = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
        if (siblings.length > 1) {
          const index = siblings.indexOf(node) + 1;
          part = `${part}:nth-of-type(${index})`;
        }
      }
      parts.unshift(part);
      node = parent;
    }
    return parts.join(" > ");
  };

  const xPath = (node) => {
    if (!node || node.nodeType !== 1) return null;
    if (node.id) return `//*[@id="${node.id.replaceAll('"', '\\"')}"]`;
    const parts = [];
    while (node && node.nodeType === 1) {
      const tag = node.tagName.toLowerCase();
      const parent = node.parentElement;
      if (!parent) {
        parts.unshift(`/${tag}`);
        break;
      }
      const siblings = Array.from(parent.children).filter((c) => c.tagName === node.tagName);
      if (siblings.length === 1) {
        parts.unshift(`/${tag}`);
      } else {
        const index = siblings.indexOf(node) + 1;
        parts.unshift(`/${tag}[${index}]`);
      }
      node = parent;
    }
    return parts.join("");
  };

  const labelText = (node) => {
    const id = node.getAttribute("id");
    if (id) {
      const label = document.querySelector(`label[for="${id.replaceAll('"', '\\"')}"]`);
      if (label) return (label.innerText || "").trim();
    }
    const wrapping = node.closest("label");
    if (wrapping) return (wrapping.innerText || "").trim();
    return "";
  };

  const tag = el.tagName.toLowerCase();
  const attributeNames = [
    "id",
    "name",
    "type",
    "placeholder",
    "value",
    "href",
    "aria-label",
    "data-testid",
    "data-test",
    "title",
    "role",
  ];
  const attributes = {};
  for (const attr of attributeNames) {
    const v = el.getAttribute(attr);
    if (v) attributes[attr] = v;
  }

  let role = attributes["role"] || null;
  if (!role) {
    if (tag === "button") role = "button";
    else if (tag === "a") role = "link";
    else if (tag === "input") {
      const t = (attributes["type"] || "text").toLowerCase();
      if (["button", "submit", "reset", "image"].includes(t)) role = "button";
      else if (["checkbox"].includes(t)) role = "checkbox";
      else if (["radio"].includes(t)) role = "radio";
      else role = "textbox";
    }
  }

  let name = attributes["aria-label"] || attributes["title"] || "";
  if (!name) name = labelText(el);
  if (!name) name = (el.innerText || "").trim();
  if (!name && (tag === "input" || tag === "textarea" || tag === "select")) {
    name = attributes["placeholder"] || attributes["name"] || "";
  }
  name = String(name || "").trim();

  const text = (tag === "input" || tag === "textarea") ? String(el.value || "").trim() : String(el.innerText || "").trim();

  return {
    tag,
    role,
    name: name || null,
    text: text || null,
    attributes,
    css_path: cssPath(el),
    xpath: xPath(el),
  };
}
"""


def _css_attr_selector(attr: str, value: str) -> str:
    """Build a safe CSS attribute selector with proper quoting."""
    return f"[{attr}={json.dumps(value)}]"


def _best_id_selector(element_id: str) -> str:
    """Prefer `#id` when safe, otherwise fall back to `[id="..."]`."""
    if _SAFE_ID_RE.match(element_id):
        return f"#{element_id}"
    return _css_attr_selector("id", element_id)


class PageExplorer:
    """
    Phase 1: Exploration & Knowledge Acquisition.

    This component turns a live Playwright `page` into a structured `PageModel`:
    - interactive elements (inputs/buttons/links/etc.)
    - metadata (title/url)
    - locator candidates (id/name/testid/xpath/css_path/get_by_role/etc.)

    The output is intentionally designed to be usable as "ground truth" for Phase 2/3.
    """

    def explore_page(self, page) -> PageModel:
        title = page.title()

        elements: list[PageElement] = []
        dom_elements = page.query_selector_all(INTERACTIVE_SELECTOR)

        element_num = 0
        for el in dom_elements:
            try:
                info = el.evaluate(ELEMENT_INFO_JS)
            except Exception:
                continue

            tag = info.get("tag")
            if not tag:
                continue

            element_num += 1
            element_uid = f"el_{element_num:04d}"

            attributes = info.get("attributes") or {}

            # Collect a set of locator candidates. Later phases can choose the best one.
            locators: dict[str, str] = {}
            css_path = info.get("css_path")
            if css_path:
                locators["css_path"] = css_path

            xpath = info.get("xpath")
            if xpath:
                locators["xpath"] = xpath

            html_id = attributes.get("id")
            if html_id:
                locators["id"] = _best_id_selector(html_id)

            name_attr = attributes.get("name")
            if name_attr:
                locators["name"] = _css_attr_selector("name", name_attr)

            testid = attributes.get("data-testid")
            if testid:
                locators["testid"] = _css_attr_selector("data-testid", testid)
            datatest = attributes.get("data-test")
            if datatest and "testid" not in locators:
                locators["datatest"] = _css_attr_selector("data-test", datatest)

            aria_label = attributes.get("aria-label")
            if aria_label:
                locators["aria-label"] = _css_attr_selector("aria-label", aria_label)

            href = attributes.get("href")
            if href:
                locators["href"] = _css_attr_selector("href", href)

            role = info.get("role")
            name = info.get("name")
            if role and name:
                locators["playwright_get_by_role"] = (
                    f'page.get_by_role({json.dumps(role)}, name={json.dumps(name)})'
                )

            text = info.get("text")
            if text:
                locators["playwright_get_by_text"] = f"page.get_by_text({json.dumps(text)})"

            # Infer likely user actions from tag/role/type.
            actions: list[str] = []
            input_type = (attributes.get("type") or "").lower()
            if tag in ["button", "a"]:
                actions.append("click")
            elif tag == "input" and input_type in ["button", "submit", "reset", "image"]:
                actions.append("click")
            elif tag == "input" and input_type in ["checkbox", "radio"]:
                actions.append("click")
            elif tag in ["input", "textarea"]:
                actions.append("type")
            elif tag == "select":
                actions.append("select")

            visible = None
            enabled = None
            try:
                visible = el.is_visible()
            except Exception:
                pass
            try:
                enabled = el.is_enabled()
            except Exception:
                pass

            elements.append(
                PageElement(
                    element_id=element_uid,
                    tag=tag,
                    role=role,
                    name=name,
                    text=(text[:300] if isinstance(text, str) else text),
                    attributes=attributes,
                    locators=locators,
                    actions=actions,
                    visible=visible,
                    enabled=enabled,
                )
            )

        return PageModel(
            url=page.url,
            title=title,
            elements=elements
        )
