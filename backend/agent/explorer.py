from __future__ import annotations

import json
import re
from typing import Any

from backend.models.page_model import PageElement, PageModel
from backend.llm.huggingface_router import HuggingFaceRouterClient, LLMUsage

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

  // Get parent form context if element is inside a form
  const getFormContext = (node) => {
    const form = node.closest("form");
    if (!form) return null;
    
    // Try to identify the form by its heading or legend
    const heading = form.querySelector("h1, h2, h3, h4, legend");
    if (heading) {
      return (heading.innerText || "").trim();
    }
    
    // Try to identify by nearby text
    const formText = (form.innerText || "").trim();
    if (formText.length < 200) {
      return formText;
    }
    
    return "form";
  };

  // Get parent section/container context
  const getContainerContext = (node) => {
    const section = node.closest("section, article, aside, nav, header, footer, main");
    if (!section) return null;
    
    const heading = section.querySelector("h1, h2, h3, h4, h5, h6");
    if (heading) {
      return (heading.innerText || "").trim();
    }
    
    return section.tagName.toLowerCase();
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
    "data-qa",
    "title",
    "role",
    "target",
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
    form_context: getFormContext(el),
    container_context: getContainerContext(el),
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

    The exploration is LLM-driven to intelligently select and prioritize elements
    based on their testing importance and semantic meaning.
    """

    def __init__(self, llm: HuggingFaceRouterClient | None = None):
        self.llm = llm or HuggingFaceRouterClient()

    def explore_page(self, page, feedback: str | None = None) -> tuple[PageModel, dict[str, Any]]:
        """
        Explore a page using LLM-driven analysis.
        
        Returns:
            Tuple of (PageModel, metadata dict with token usage and provider info)
            
        Raises:
            RuntimeError if LLM is not configured
        """
        if not self.llm.is_configured():
            raise RuntimeError(
                "LLM is not configured. Page exploration requires a configured LLM provider."
            )

        title = page.title()
        url = page.url

        # First, extract raw DOM elements
        raw_elements = self._extract_raw_elements(page)
        
        # Use LLM to analyze and prioritize elements
        analyzed_elements, usage = self._llm_analyze_elements(
            url=url,
            title=title,
            raw_elements=raw_elements,
            feedback=feedback
        )
        
        return PageModel(
            url=url,
            title=title,
            elements=analyzed_elements
        ), {
            "tokens_used": usage.total_tokens,
            "provider": "huggingface_router",
            "model": self.llm.model,
        }

    def _extract_raw_elements(self, page) -> list[dict[str, Any]]:
        """Extract raw element information from the page DOM."""
        raw_elements = []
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
            
            attributes = info.get("attributes") or {}

            # Collect a set of locator candidates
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
            
            data_qa = attributes.get("data-qa")
            if data_qa:
                locators["data-qa"] = _css_attr_selector("data-qa", data_qa)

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

            # Infer likely user actions from tag/role/type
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

            # Check if link opens in new tab
            opens_new_tab = attributes.get("target") == "_blank"

            raw_elements.append({
                "element_num": element_num,
                "tag": tag,
                "role": role,
                "name": name,
                "text": (text[:300] if isinstance(text, str) else text),
                "attributes": attributes,
                "locators": locators,
                "actions": actions,
                "visible": visible,
                "enabled": enabled,
                "form_context": info.get("form_context"),
                "container_context": info.get("container_context"),
                "opens_new_tab": opens_new_tab,
            })

        # Detect duplicates - elements with same role+name combination
        duplicates_map = self._detect_duplicates(raw_elements)
        
        # Add duplicate info to elements
        for el in raw_elements:
            key = (el["role"], el["name"])
            if key in duplicates_map and len(duplicates_map[key]) > 1:
                el["is_duplicate"] = True
                el["duplicate_count"] = len(duplicates_map[key])
                el["disambiguation_hint"] = self._create_disambiguation_hint(el)
            else:
                el["is_duplicate"] = False

        return raw_elements

    def _detect_duplicates(self, elements: list[dict[str, Any]]) -> dict[tuple, list[int]]:
        """Detect elements with duplicate role+name combinations."""
        duplicates = {}
        for el in elements:
            key = (el["role"], el["name"])
            if key not in duplicates:
                duplicates[key] = []
            duplicates[key].append(el["element_num"])
        return duplicates

    def _create_disambiguation_hint(self, element: dict[str, Any]) -> str:
        """Create a hint for disambiguating duplicate elements."""
        hints = []
        
        if element.get("form_context"):
            hints.append(f"in '{element['form_context']}' form")
        
        if element.get("container_context"):
            hints.append(f"in '{element['container_context']}' section")
        
        # Add data-qa or data-test attribute as hint
        if element["attributes"].get("data-qa"):
            hints.append(f"data-qa='{element['attributes']['data-qa']}'")
        elif element["attributes"].get("data-test"):
            hints.append(f"data-test='{element['attributes']['data-test']}'")
        
        return " | ".join(hints) if hints else "check parent context"

    def _llm_analyze_elements(
        self,
        url: str,
        title: str,
        raw_elements: list[dict[str, Any]],
        feedback: str | None,
    ) -> tuple[list[PageElement], LLMUsage]:
        """
        Use LLM to analyze raw elements and determine which ones are important for testing.
        
        The LLM will:
        - Identify critical elements for testing
        - Prioritize elements based on user flow importance
        - Understand duplicate elements and provide disambiguation
        - Analyze page structure and relationships
        - Provide semantic understanding of element purposes
        """
        system = (
            "You are an expert QA engineer analyzing a web page for test automation.\n"
            "Your task is to examine the provided page elements and select ALL elements that should be included in test automation.\n"
            "Pay special attention to:\n"
            "- DUPLICATE ELEMENTS: When multiple elements have the same role+name, note their context (form, section, data attributes)\n"
            "- ELEMENT CONTEXT: Consider form_context and container_context to understand element relationships\n"
            "- LINK BEHAVIOR: Note if links open in new tabs (opens_new_tab=true)\n"
            "- DISAMBIGUATION: Use data-qa, data-test, or context to create unique locators\n"
            "\n"
            "Focus on:\n"
            "- Interactive elements (buttons, links, inputs, forms)\n"
            "- Navigation elements\n"
            "- Critical user flows and actions\n"
            "- Form controls and validation points\n"
            "- State-changing actions\n"
            "\n"
            "Return ONLY valid JSON (no markdown). Use double quotes and valid JSON types.\n"
            "For each selected element, provide its element_num and specific guidance for test creation."
        )

        schema = {
            "selected_elements": [
                {
                    "element_num": 1,
                    "testing_priority": "critical|high|medium|low",
                    "rationale": "Brief explanation of why this element is important for testing",
                    "test_guidance": "Specific guidance for creating tests (e.g., 'Use data-qa attribute to disambiguate from other email inputs')",
                }
            ],
            "page_analysis": {
                "page_type": "login|search|form|dashboard|ecommerce|content|navigation|other",
                "key_flows": ["list", "of", "key", "user", "flows"],
                "testing_focus": "Overall testing strategy recommendation",
                "duplicate_warnings": ["List of duplicate elements that need disambiguation"],
            },
        }

        # Prepare enhanced element data for LLM
        elements_for_llm = []
        for el in raw_elements[:200]:  # Limit to prevent token overflow
            element_data = {
                "element_num": el["element_num"],
                "tag": el["tag"],
                "role": el["role"],
                "name": el["name"],
                "text": (el["text"][:100] if el["text"] else None),
                "type": el["attributes"].get("type"),
                "id": el["attributes"].get("id"),
                "data_qa": el["attributes"].get("data-qa"),
                "data_test": el["attributes"].get("data-test"),
                "visible": el["visible"],
                "enabled": el["enabled"],
                "actions": el["actions"],
                "opens_new_tab": el.get("opens_new_tab", False),
            }
            
            # Add duplicate info
            if el.get("is_duplicate"):
                element_data["is_duplicate"] = True
                element_data["duplicate_count"] = el["duplicate_count"]
                element_data["disambiguation_hint"] = el["disambiguation_hint"]
            
            # Add context info
            if el.get("form_context"):
                element_data["form_context"] = el["form_context"][:100]
            if el.get("container_context"):
                element_data["container_context"] = el["container_context"][:100]
            
            elements_for_llm.append(element_data)

        user = {
            "page": {"url": url, "title": title},
            "elements": elements_for_llm,
            "feedback": feedback or "",
            "instructions": [
                "Select ALL elements that are relevant for testing the page.",
                "Include all interactive elements (buttons, links, inputs, etc.).",
                "Prioritize elements based on their importance to user flows.",
                "For DUPLICATE elements (is_duplicate=true), provide specific disambiguation guidance.",
                "Use data-qa, data-test, form_context, or container_context for unique identification.",
                "Note which links open in new tabs to avoid timeout issues in tests.",
                "Consider accessibility and user experience in your analysis.",
                "Be comprehensive - err on the side of including more elements rather than fewer.",
            ],
            "schema": schema,
        }

        user_json = json.dumps(user, ensure_ascii=False, separators=(",", ":"))

        obj, usage = self.llm.chat_json(
            system=system,
            user=user_json,
            temperature=0.3,
            max_tokens=4000
        )

        # Map selected elements back to full PageElement objects
        selected_nums = {
            item["element_num"]: item 
            for item in obj.get("selected_elements", [])
        }
        
        elements = []
        for raw_el in raw_elements:
            el_num = raw_el["element_num"]
            if el_num in selected_nums:
                element_uid = f"el_{el_num:04d}"
                selection_info = selected_nums[el_num]
                
                # Store test guidance and duplicate info in attributes for later phases
                enhanced_attributes = dict(raw_el["attributes"])
                
                if raw_el.get("is_duplicate"):
                    enhanced_attributes["_duplicate_warning"] = f"Duplicate element (count: {raw_el['duplicate_count']}). {raw_el['disambiguation_hint']}"
                
                if selection_info.get("test_guidance"):
                    enhanced_attributes["_test_guidance"] = selection_info["test_guidance"]
                
                if raw_el.get("form_context"):
                    enhanced_attributes["_form_context"] = raw_el["form_context"]
                
                if raw_el.get("opens_new_tab"):
                    enhanced_attributes["_opens_new_tab"] = "true"
                
                elements.append(
                    PageElement(
                        element_id=element_uid,
                        tag=raw_el["tag"],
                        role=raw_el["role"],
                        name=raw_el["name"],
                        text=raw_el["text"],
                        attributes=enhanced_attributes,
                        locators=raw_el["locators"],
                        actions=raw_el["actions"],
                        visible=raw_el["visible"],
                        enabled=raw_el["enabled"],
                    )
                )

        return elements, usage
