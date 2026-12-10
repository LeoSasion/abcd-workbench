import assert from 'node:assert/strict';

export function compileTypeScriptFixture(typescript, source, fileName) {
  const compilerOptions = { target: typescript.ScriptTarget.ES2020, module: typescript.ModuleKind.CommonJS };
  if (fileName?.endsWith('.tsx')) compilerOptions.jsx = typescript.JsxEmit.ReactJSX;
  const { outputText } = typescript.transpileModule(source, { fileName, compilerOptions });
  return (imports, globals = {}) => {
    const exports = {};
    const requireFixture = (name) => {
      assert.ok(Object.hasOwn(imports, name), `Unexpected TypeScript fixture import: ${name}`);
      return imports[name];
    };
    const evaluate = new Function('require', 'exports', ...Object.keys(globals), outputText);
    evaluate(requireFixture, exports, ...Object.values(globals));
    return exports;
  };
}

export function createHookFixture() {
  const slots = [];
  let hookIndex = 0;
  let effects = [];
  function nextSlot() {
    const index = hookIndex++;
    return slots[index] ??= {};
  }
  const sameDeps = (previous, next) => previous?.length === next.length
    && next.every((value, index) => Object.is(value, previous[index]));
  function useMemo(makeValue, deps) {
    const slot = nextSlot();
    if (!sameDeps(slot.deps, deps)) {
      slot.value = makeValue();
      slot.deps = deps;
    }
    return slot.value;
  }
  const react = {
    useState(initial) {
      const slot = nextSlot();
      if (!Object.hasOwn(slot, 'value')) {
        slot.value = typeof initial === 'function' ? initial() : initial;
        slot.set = (next) => { slot.value = typeof next === 'function' ? next(slot.value) : next; };
      }
      return [slot.value, slot.set];
    },
    useRef(current) {
      const slot = nextSlot();
      return slot.ref ??= { current };
    },
    useMemo,
    useCallback: (callback, deps) => useMemo(() => callback, deps),
    useEffect(setup, deps) {
      const slot = nextSlot();
      if (!sameDeps(slot.deps, deps)) {
        slot.deps = deps;
        effects.push(() => {
          slot.cleanup?.();
          slot.cleanup = setup();
        });
      }
    },
    useDeferredValue: (value) => value,
  };
  return {
    react,
    render(component) {
      hookIndex = 0;
      effects = [];
      const rendered = component();
      effects.forEach((run) => run());
      return rendered;
    },
    reset() { slots.length = 0; },
  };
}
