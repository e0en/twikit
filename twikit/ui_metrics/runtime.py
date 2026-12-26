"""Run the existing UI metrics function without Python bytecode rewriting."""

import quickjs

# Keep the mock DOM inside the JS context. No Python callbacks are exposed.
_DOCUMENT = """
const document = {
    elements: [],
    createElement(tagName) {
        const element = {
            tagName, parentNode: null,
            appendChild(child) { child.parentNode = this; },
            remove() {
                document.elements = document.elements.filter(el => el !== this);
            },
            removeChild(child) { child.remove(); },
            setAttribute() {},
            get children() {
                return document.elements.filter(el => el.parentNode === this);
            },
            get lastElementChild() { return this.children.at(-1); }
        };
        this.elements.push(element);
        return element;
    },
    getElementsByTagName(tag) {
        return this.elements.filter(el => el.tagName === tag);
    }
};
document.createElement("body");
"""


def evaluate(body: str) -> str:
    context = quickjs.Context()
    context.set_memory_limit(16 * 1024 * 1024)
    context.set_time_limit(1)
    context.eval(_DOCUMENT)
    return context.eval("JSON.stringify((function() " + body + ")())")
