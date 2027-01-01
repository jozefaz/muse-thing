/* tslint:disable */
/* eslint-disable */

export type GestureReason = 'initial' | 'reconnect';

export interface FlashThingOptions {
    /** reads a whole file out of the bundle */
    readAll: (path: string) => Promise<Uint8Array>;
    /** streams a file out of the bundle, so a multi-hundred-megabyte image never lands in memory at once */
    open: (path: string) => Promise<{ size: number; read: (length: number) => Promise<Uint8Array> }>;
    /** Resolves once the user has clicked something. */
    awaitGesture: (reason: GestureReason) => Promise<void>;
    /** Flash over fastboot against mainline u-boot instead of amlogic burn mode */
    fastboot?: boolean;
    /** Treat every raw write as sparse, skipping all-zero chunks. Fastboot only, defaults to false. */
    forceSparse?: boolean;
    logLevelDirective?: string;
}



export class FlashThing {
    free(): void;
    [Symbol.dispose](): void;
    bulkcmd(command: string): Promise<string>;
    console(command: string): Promise<string>;
    flash(): Promise<void>;
    getNumSteps(): number;
    constructor(on_event: Function, options: FlashThingOptions);
    openJson(meta: string): Promise<void>;
    unbrick(path: string): Promise<void>;
}

export type InitInput = RequestInfo | URL | Response | BufferSource | WebAssembly.Module;

export interface InitOutput {
    readonly memory: WebAssembly.Memory;
    readonly __wbg_flashthing_free: (a: number, b: number) => void;
    readonly flashthing_bulkcmd: (a: number, b: number, c: number) => any;
    readonly flashthing_console: (a: number, b: number, c: number) => any;
    readonly flashthing_flash: (a: number) => any;
    readonly flashthing_getNumSteps: (a: number) => number;
    readonly flashthing_new: (a: any, b: any) => number;
    readonly flashthing_openJson: (a: number, b: number, c: number) => any;
    readonly flashthing_unbrick: (a: number, b: number, c: number) => any;
    readonly wasm_bindgen_39d89baeb05a9f75___convert__closures_____invoke___wasm_bindgen_39d89baeb05a9f75___JsValue__core_9b3796e30d99ddb7___result__Result_____wasm_bindgen_39d89baeb05a9f75___JsError___true_: (a: number, b: number, c: any) => [number, number];
    readonly wasm_bindgen_39d89baeb05a9f75___convert__closures_____invoke___js_sys_bf29ece1b88475b7___Array_web_sys_fa01151ee455bab2___features__gen_UsbDevice__UsbDevice___core_9b3796e30d99ddb7___result__Result_____wasm_bindgen_39d89baeb05a9f75___JsError___true_: (a: number, b: number, c: any) => [number, number];
    readonly wasm_bindgen_39d89baeb05a9f75___convert__closures_____invoke___js_sys_bf29ece1b88475b7___Array_web_sys_fa01151ee455bab2___features__gen_UsbDevice__UsbDevice___core_9b3796e30d99ddb7___result__Result_____wasm_bindgen_39d89baeb05a9f75___JsError___true__2: (a: number, b: number, c: any) => [number, number];
    readonly wasm_bindgen_39d89baeb05a9f75___convert__closures_____invoke___js_sys_bf29ece1b88475b7___Array_web_sys_fa01151ee455bab2___features__gen_UsbDevice__UsbDevice___core_9b3796e30d99ddb7___result__Result_____wasm_bindgen_39d89baeb05a9f75___JsError___true__3: (a: number, b: number, c: any) => [number, number];
    readonly wasm_bindgen_39d89baeb05a9f75___convert__closures_____invoke___js_sys_bf29ece1b88475b7___Function_fn_wasm_bindgen_39d89baeb05a9f75___JsValue_____wasm_bindgen_39d89baeb05a9f75___sys__Undefined___js_sys_bf29ece1b88475b7___Function_fn_wasm_bindgen_39d89baeb05a9f75___JsValue_____wasm_bindgen_39d89baeb05a9f75___sys__Undefined_______true_: (a: number, b: number, c: any, d: any) => void;
    readonly __wbindgen_malloc: (a: number, b: number) => number;
    readonly __wbindgen_realloc: (a: number, b: number, c: number, d: number) => number;
    readonly __wbindgen_exn_store: (a: number) => void;
    readonly __externref_table_alloc: () => number;
    readonly __wbindgen_externrefs: WebAssembly.Table;
    readonly __wbindgen_free: (a: number, b: number, c: number) => void;
    readonly __wbindgen_destroy_closure: (a: number, b: number) => void;
    readonly __externref_table_dealloc: (a: number) => void;
    readonly __wbindgen_start: () => void;
}

export type SyncInitInput = BufferSource | WebAssembly.Module;

/**
 * Instantiates the given `module`, which can either be bytes or
 * a precompiled `WebAssembly.Module`.
 *
 * @param {{ module: SyncInitInput }} module - Passing `SyncInitInput` directly is deprecated.
 *
 * @returns {InitOutput}
 */
export function initSync(module: { module: SyncInitInput } | SyncInitInput): InitOutput;

/**
 * If `module_or_path` is {RequestInfo} or {URL}, makes a request and
 * for everything else, calls `WebAssembly.instantiate` directly.
 *
 * @param {{ module_or_path: InitInput | Promise<InitInput> }} module_or_path - Passing `InitInput` directly is deprecated.
 *
 * @returns {Promise<InitOutput>}
 */
export default function __wbg_init (module_or_path?: { module_or_path: InitInput | Promise<InitInput> } | InitInput | Promise<InitInput>): Promise<InitOutput>;
