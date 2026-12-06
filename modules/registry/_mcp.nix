# The MCP server registry (design D4, agentic-mcp-registry spec).
#
# Exactly ONE definition per server, carrying its tier membership
# (`user` — home-manager plane; `project` — per-repo `.mcp.json` /
# opencode config); a server lives in both tiers without duplicating its
# definition. Delivery adapters (see modules/adapters/) feed this set
# into the upstream registries — core maps schema, it does not render
# file formats.
#
# Secret requirements reuse the backend abstraction from
# modules/secrets.nix: stdio servers get their binaries wrapped, http
# servers get client-side `''${VAR}` header expansion with the variable
# exported by the shell bootstrap from the same backend.
{
  lib,
  config,
  ...
}: let
  cfg = config.agentic.mcp;
  secretsLib = config.agentic.secrets.lib;

  serverType = lib.types.submodule ({name, ...}: {
    options = {
      tiers = lib.mkOption {
        type = lib.types.listOf (lib.types.enum ["user" "project"]);
        default = ["project"];
        description = ''
          Delivery tiers this server belongs to. `user` renders into
          the home-manager plane; `project` into per-repo artifacts
          (`.mcp.json`, opencode config). One definition may carry
          both.
        '';
      };

      type = lib.mkOption {
        type = lib.types.enum ["stdio" "http"];
        default = "stdio";
        description = "Transport: a wrapped local process (stdio) or a remote endpoint (http).";
      };

      command = lib.mkOption {
        type = lib.types.nullOr (lib.types.functionTo lib.types.str);
        default = null;
        description = ''
          stdio only: package selector returning the executable path
          (`pkgs: lib.getExe pkgs.<server>`). A selector function so
          one flake-level definition serves every system, and so the
          server package is pinned by the consumer's flake.lock
          (registry entries MUST NOT invoke unlocked references).
        '';
      };

      args = lib.mkOption {
        type = lib.types.listOf lib.types.str;
        default = [];
        description = "stdio only: arguments passed to the server command.";
      };

      env = lib.mkOption {
        type = lib.types.attrsOf lib.types.str;
        default = {};
        description = "stdio only: plain (non-secret) environment for the server process.";
      };

      url = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = "http only: the server endpoint.";
      };

      headers = lib.mkOption {
        type = lib.types.attrsOf lib.types.str;
        default = {};
        description = ''
          http only: request headers. Secret-bearing headers reference
          an environment variable (`Bearer ''${TOKEN}`) expanded
          client-side; declare the variable under `secrets` so the
          bootstrap exports it from the secret backend.
        '';
      };

      oauth = lib.mkOption {
        type = lib.types.nullOr (lib.types.submodule {
          options = {
            clientId = lib.mkOption {
              type = lib.types.str;
              description = "Public OAuth client ID; credentials stay in the client's native storage.";
            };
            scopes = lib.mkOption {
              type = lib.types.listOf lib.types.str;
              default = [];
              description = "OAuth scopes requested by interactive clients.";
            };
            callbackPort = lib.mkOption {
              type = lib.types.nullOr lib.types.port;
              default = null;
              description = "Optional loopback callback port for Claude Code.";
            };
          };
        });
        default = null;
        description = "HTTP public-client OAuth enrollment metadata, without credentials.";
      };

      secrets = lib.mkOption {
        type = lib.types.attrsOf config.agentic.secrets.refType;
        default = {};
        description = ''
          Secret requirements as ENV_VAR -> ref. stdio: exported by
          the wrapper before exec. http: exported by the shell
          bootstrap for client-side header expansion. Values are
          resolved at runtime by the selected backend CLI and never
          land in rendered artifacts or the store.
        '';
      };

      external = lib.mkOption {
        type = lib.types.bool;
        default = false;
        description = ''
          Escape hatch: the server is declared (so agent references
          validate) but delivery is ad-hoc or runtime-only — no
          rendered configuration is produced and agent references to
          it warn instead of failing.
        '';
      };

      cliEquivalent = lib.mkOption {
        type = lib.types.nullOr lib.types.str;
        default = null;
        description = ''
          CLI invocation providing the same function as this server,
          for harnesses without core MCP support (Pi). Servers an
          agent may need on EVERY harness (knowledge search at
          minimum) must set this; it is surfaced in generated docs
          and collected by `agentic.mcp.lib.cliEquivalents`. See
          docs/harness-coverage.md.
        '';
      };

      _name = lib.mkOption {
        type = lib.types.str;
        default = name;
        internal = true;
        readOnly = true;
      };
    };
  });

  deliverable = lib.filterAttrs (_: s: !s.external) cfg.servers;

  # Canonical rendering (Claude Code schema — the common denominator
  # every adapter maps from). stdio servers with secrets resolve to a
  # wrapped binary; http servers pass headers through untouched.
  render = pkgs: name: def:
    if def.external
    then throw "agentic.mcp.servers.${name} is external — it has no renderable delivery"
    else if def.type == "http" && def.secrets != {} && cfg.httpSecretDelivery == "proxy"
    then let
      python = cfg.httpProxyPython pkgs;
      settings = (pkgs.formats.json {}).generate "${name}-http-endpoint.json" {
        inherit (def) url headers;
      };
      bridge = pkgs.writeShellScript "${name}-http-bridge" ''
        unset PYTHONPATH
        exec ${python}/bin/python ${./_http_bridge.py} ${settings}
      '';
      wrapped = secretsLib.wrapServer pkgs {
        name = "${name}-mcp-wrapped";
        bin = toString bridge;
        inherit (def) secrets;
        extraEnv = def.env;
      };
    in
      assert lib.assertMsg (def.oauth == null) "Secret-bearing HTTP proxies cannot also use client OAuth";
      assert lib.assertMsg (def.url != null) "HTTP MCP bridge requires a URL"; {
        type = "stdio";
        command = "${wrapped}/bin/${name}-mcp-wrapped";
      }
    else if def.type == "http"
    then
      {
        type = "http";
        url =
          if def.url != null
          then def.url
          else throw "agentic.mcp.servers.${name}: http server requires `url`";
      }
      // lib.optionalAttrs (def.headers != {}) {inherit (def) headers;}
      // lib.optionalAttrs (def.oauth != null) {
        oauth =
          {inherit (def.oauth) clientId;}
          // lib.optionalAttrs (def.oauth.scopes != []) {scopes = lib.concatStringsSep " " def.oauth.scopes;}
          // lib.optionalAttrs (def.oauth.callbackPort != null) {inherit (def.oauth) callbackPort;};
      }
    else let
      bin =
        if def.command != null
        then def.command pkgs
        else throw "agentic.mcp.servers.${name}: stdio server requires `command`";
      wrapped =
        if def.secrets == {}
        then bin
        else "${secretsLib.wrapServer pkgs {
          name = "${name}-mcp-wrapped";
          inherit bin;
          inherit (def) secrets;
        }}/bin/${name}-mcp-wrapped";
    in
      {
        type = "stdio";
        command = wrapped;
      }
      // lib.optionalAttrs (def.args != []) {inherit (def) args;}
      // lib.optionalAttrs (def.env != {}) {inherit (def) env;};

  envHeader = value:
    if builtins.isString value
    then builtins.match ''\$[{]([A-Za-z_][A-Za-z0-9_]*)[}]'' value
    else null;

  bearerHeader = value:
    if builtins.isString value
    then builtins.match ''Bearer \$[{]([A-Za-z_][A-Za-z0-9_]*)[}]'' value
    else null;

  transformCodexServer = _: server: let
    headers = server.headers or {};
    bearerMatch =
      if headers ? Authorization
      then bearerHeader headers.Authorization
      else null;
    remainingHeaders =
      if bearerMatch != null
      then builtins.removeAttrs headers ["Authorization"]
      else headers;
    envHeaders = lib.filterAttrs (_: value: envHeader value != null) remainingHeaders;
    staticHeaders = lib.filterAttrs (_: value: envHeader value == null) remainingHeaders;
  in
    lib.optionalAttrs ((server.command or null) != null) {inherit (server) command;}
    // lib.optionalAttrs ((server.args or []) != []) {inherit (server) args;}
    // lib.optionalAttrs ((server.env or {}) != {}) {inherit (server) env;}
    // lib.optionalAttrs ((server.url or null) != null) {inherit (server) url;}
    // lib.optionalAttrs ((server.oauth or null) != null) {
      oauth = {client_id = server.oauth.clientId;};
    }
    # Codex reads OAuth scopes from the server table, not from [oauth], which
    # accepts only client_id and the callback settings (codex-rs
    # config/src/mcp_types.rs).
    // lib.optionalAttrs ((server.oauth.scopes or "") != "") {
      scopes = lib.splitString " " server.oauth.scopes;
    }
    // lib.optionalAttrs (staticHeaders != {}) {http_headers = staticHeaders;}
    // lib.optionalAttrs (envHeaders != {}) {
      env_http_headers = lib.mapAttrs (_: value: builtins.elemAt (envHeader value) 0) envHeaders;
    }
    // lib.optionalAttrs (bearerMatch != null) {
      bearer_token_env_var = builtins.elemAt bearerMatch 0;
    };

  # Match `agy mcp add`: transport is selected by command vs serverUrl.
  # OAuth state stays client-owned. Only clientId is documented for public
  # client config; do not treat Claude's scope/callback keys as agy settings.
  transformAntigravityServer = _: server:
    builtins.removeAttrs server ["type" "url" "oauth"]
    // lib.optionalAttrs (server ? url) {serverUrl = server.url;}
    // lib.optionalAttrs (server ? oauth) {
      oauth = {inherit (server.oauth) clientId;};
    };
in {
  options.agentic.mcp = {
    httpSecretDelivery = lib.mkOption {
      type = lib.types.enum ["environment" "proxy"];
      default = "environment";
      description = "Deliver HTTP credentials through client environment or an isolated stdio bridge.";
    };
    httpProxyPython = lib.mkOption {
      type = lib.types.functionTo lib.types.package;
      default = pkgs: pkgs.python3.withPackages (ps: [(ps.toPythonModule pkgs.mcp-proxy)]);
      description = "Python environment containing pinned upstream mcp-proxy.";
    };
    projectServers = lib.mkOption {
      type = lib.types.nullOr (lib.types.listOf lib.types.str);
      default = null;
      description = "Select project-tier servers from the shared registry; null selects every project server.";
    };
    servers = lib.mkOption {
      type = lib.types.attrsOf serverType;
      default = {};
      description = "The MCP server registry: one definition per server, merged across layers.";
    };

    lib = lib.mkOption {
      type = lib.types.raw;
      readOnly = true;
      description = ''
        Registry helpers for delivery adapters and the agent registry:
        `serversForTier`, `render`, `renderTier`, `renderCodexTier`,
        `renderAntigravityTier`, `httpSecretRefs`, `validateAgentRefs`.
      '';
    };
  };

  config.agentic.mcp.lib = {
    inherit render;
    # Upstream's OpenCode transport mapper drops OAuth metadata. Its extra
    # configuration merges after that mapper, so preserve only these fields.
    openCodeOAuth = pkgs: tier:
      lib.mapAttrs (_: server: {
        oauth =
          {
            clientId = server.oauth.clientId;
          }
          // lib.optionalAttrs ((server.oauth.scopes or "") != "") {
            scope = server.oauth.scopes;
          };
      }) (lib.filterAttrs (_: server: (server.oauth or null) != null)
        (cfg.lib.renderTier pkgs tier));

    serversForTier = tier: let
      missing = lib.filter (name: !(cfg.servers ? ${name})) (
        if cfg.projectServers == null
        then []
        else cfg.projectServers
      );
    in
      assert lib.assertMsg (tier != "project" || cfg.projectServers == null || missing == [])
      "Unknown project MCP selection";
        lib.filterAttrs (name: s:
          lib.elem tier s.tiers
          && (tier != "project" || cfg.projectServers == null || lib.elem name cfg.projectServers))
        deliverable;

    # Everything an adapter needs for one tier, rendered.
    renderTier = pkgs: tier:
      lib.mapAttrs (render pkgs)
      (cfg.lib.serversForTier tier);

    # Codex's TOML schema names HTTP header fields differently from the
    # registry's Claude-shaped common representation. Keep that mapping in
    # the adapter layer while preserving the single server definition set.
    renderCodexTier = pkgs: tier:
      lib.mapAttrs transformCodexServer (
        lib.mapAttrs (render pkgs)
        (cfg.lib.serversForTier tier)
      );

    renderAntigravityTier = pkgs: tier:
      lib.mapAttrs transformAntigravityServer (cfg.lib.renderTier pkgs tier);

    # Secret requirements of http servers (any tier) — the set the
    # shell bootstrap must export for client-side header expansion.
    httpSecretRefs = lib.foldlAttrs (
      acc: _: def:
        acc // def.secrets
    ) {} (lib.filterAttrs (_: s: s.type == "http" && cfg.httpSecretDelivery == "environment") deliverable);

    # Servers reachable without MCP (Pi coverage): name -> CLI
    # invocation. Surfaced in generated docs so MCP-less harnesses
    # know the equivalent path.
    cliEquivalents =
      lib.mapAttrs (_: s: s.cliEquivalent)
      (lib.filterAttrs (_: s: s.cliEquivalent != null) cfg.servers);

    # Eval-time validation of agent-declared MCP requirements: an
    # undefined reference fails naming the agent and the server; a
    # reference to an `external` entry warns (delivery not guaranteed)
    # but passes.
    validateAgentRefs = agentName: refs: let
      missing = lib.filter (r: !(cfg.servers ? ${r})) refs;
      externals = lib.filter (r: (cfg.servers.${r}.external or false)) refs;
    in
      if missing != []
      then
        throw ''
          agentic.agents.${agentName} requires undefined MCP server(s): ${lib.concatStringsSep ", " missing}.
          Define them in agentic.mcp.servers (or mark an ad-hoc server `external = true`).''
      else if externals != []
      then
        lib.warn
        "agentic.agents.${agentName} references external MCP server(s) ${lib.concatStringsSep ", " externals} — delivery is not managed by the registry"
        refs
      else refs;
  };
}
