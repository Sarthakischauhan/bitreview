using Workerd = import "/workerd/workerd.capnp";
const config :Workerd.Config = (
 services = [
  (name = "main", worker = (
    compatibilityDate = "2025-12-01",
    modules = [(name = "worker.mjs", esModule = embed "worker.mjs")],
    bindings = [(name = "WEBHOOK_SECRET", text = embed "secret.txt"),(name = "BACKEND_URL", text = "http://127.0.0.1:8080")]
  )),
  (name = "internet", network = (allow = ["127.0.0.1/32"]))
 ],
 sockets = [(name = "http", address = "127.0.0.1:8787", http = (), service = "main")]
);
