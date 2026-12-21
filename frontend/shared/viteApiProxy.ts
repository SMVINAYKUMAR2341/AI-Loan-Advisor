// Mirror Nginx only when the portal opts into the same-origin API.
export function viteApiProxy(apiUrl: string | undefined) {
  if (apiUrl?.replace(/\/+$/, "") !== "/api") return undefined;

  return {
    "^/api(?:/|[?]|$)": {
      target: "http://127.0.0.1:8000",
      rewrite: (url: string) => url.replace(/^\/api\/?/, "/"),
    },
  };
}
