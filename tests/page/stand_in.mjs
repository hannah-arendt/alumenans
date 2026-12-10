// What the page's modules expect around them, as far as these tests go: the
// address of the window, the catalog's functions, and elements that can be
// found by id. Import this before any module of the page.

globalThis.location = {search: "?session=secret"};
globalThis.UI_LANG = "en";
// The key stands for its text: the tests are of logic, not of wording.
globalThis.tr = key => key;
globalThis.trn = (key, n) => `${key}:${n}`;

/* An element that remembers what is set on it, and the listeners it is given. */
export function element(){
  const attributes = new Map();
  const listeners = new Map();
  return {
    dataset: {},
    setAttribute: (name, value) => attributes.set(name, String(value)),
    getAttribute: name => attributes.has(name) ? attributes.get(name) : null,
    removeAttribute: name => attributes.delete(name),
    addEventListener: (name, listener) => listeners.set(name, listener),
    load(){},
    pause(){},
    fire(name){
      const listener = listeners.get(name);
      listeners.delete(name);
      if (listener) listener();
    },
  };
}

const elements = new Map();
globalThis.document = {
  getElementById(id){
    if (!elements.has(id)) elements.set(id, element());
    return elements.get(id);
  },
  querySelectorAll: () => [],
};

