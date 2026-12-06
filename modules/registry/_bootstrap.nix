# Project shell bootstrap building blocks (design D6/D9, agentic-devenv
# spec) — transport-neutral: consumed by the flake-parts adapter
# (modules/adapters/devenv.nix) AND the devenv-native shim (/devenv.nix)
# so both transports produce the same artifact set.
#
# Devenv's managed-file lifecycle places `.mcp.json`,
# `.codex/config.toml`, `.agents/mcp_config.json`, and the OpenCode config.
# On shell entry this
# module also links Pi's native `.pi/mcp.json` to the same project-tier
# MCP artifact because Pi does not read Claude's root-level filename,
# then idempotently places agent directories, the generated `.serena/project.yml` +
# read-only memory namespace and the
# http-secret exports. `AGENTS.md`/`CLAUDE.md` are committed artifacts,
# never shell-entry placements.
#
# cwd-safety: no `.git` assumptions at all — only workspace-relative
# writes, so gitlink files and `__worktrees` indirection cannot break
# it. (The historical worktree failure lived in devenv/direnv init
# BEFORE enterShell; the worktree-setup script's probe handles that.)
{
  lib,
  config,
  agenticInputs,
  ...
}: let
  acfg = config.agentic;
  mcpLib = import "${agenticInputs.mcpServersSrc}/lib";

  projectConfigFor = pkgs: flavor:
    if flavor == "antigravity"
    then
      (pkgs.formats.json {}).generate "antigravity-project-mcp.json" {
        mcpServers = acfg.mcp.lib.renderAntigravityTier pkgs "project";
      }
    else
      (mcpLib.evalModule pkgs (
        {
          inherit flavor;
          settings.servers =
            if flavor == "codex"
            then acfg.mcp.lib.renderCodexTier pkgs "project"
            else acfg.mcp.lib.renderTier pkgs "project";
        }
        // lib.optionalAttrs (flavor == "opencode") {
          settings = {
            servers = acfg.mcp.lib.renderTier pkgs "project";
            mcp = acfg.mcp.lib.openCodeOAuth pkgs "project";
          };
        }
        // lib.optionalAttrs (flavor == "codex") {
          format = "toml";
          fileName = "config.toml";
        }
      ))
    .config
    .configFile;

  # The pinned upstream module does not provide an Antigravity flavor.
  # Use the same devenv managed-file lifecycle under both transports.
  projectFiles = pkgs: {
    ".agents/mcp_config.json".source = projectConfigFor pkgs "antigravity";
  };

  managedMcpConfig = pkgs: {
    flavors = {
      claude-code = {
        enable = true;
        settings.servers = acfg.mcp.lib.renderTier pkgs "project";
      };
      codex = {
        enable = true;
        settings.servers = acfg.mcp.lib.renderCodexTier pkgs "project";
      };
      opencode = {
        enable = true;
        settings = {
          "$schema" = "https://opencode.ai/config.json";
          mcp = acfg.mcp.lib.openCodeOAuth pkgs "project";
          servers = acfg.mcp.lib.renderTier pkgs "project";
        };
      };
    };
  };

  bootstrapScript = pkgs: ''
    # agentic bootstrap — idempotent; re-entry changes nothing when
    # inputs are unchanged.
    mkdir -p .pi
    [ "$(readlink .pi/mcp.json 2>/dev/null)" = ${projectConfigFor pkgs "claude-code"} ] \
      || ln -sfn ${projectConfigFor pkgs "claude-code"} .pi/mcp.json
    ${acfg.agentsLib.placeScript pkgs}
    # Knowledge memory plane: generated namespace + project.yml.
    ${acfg.memoryPlane.lib.placeScript pkgs}
    ${acfg.memoryPlane.lib.ignoreWarningScript pkgs}
    ${lib.optionalString (acfg.knowledgeSearch.collections != {}) (acfg.knowledgeSearch.lib.refreshScript pkgs)}
    # Work tracking: core-owned Backlog.md project config.
    ${acfg.workTracking.lib.placeScript pkgs}
    ${lib.optionalString (acfg.secrets.backend == "secretspec" && acfg.secrets.managedEnvironment != []) ''
      # Clear credentials inherited from shells created before scoped delivery.
      unset ${lib.concatStringsSep " " acfg.secrets.managedEnvironment}
    ''}
    # Legacy HTTP delivery only; scoped bridges require no shell credentials.
    ${acfg.secrets.lib.exportsScript acfg.mcp.lib.httpSecretRefs}
  '';
in {
  options.agentic.devenvLib = lib.mkOption {
    type = lib.types.raw;
    readOnly = true;
    description = "Bootstrap building blocks: `bootstrapScript pkgs`, `projectConfigFor pkgs flavor`, `projectFiles pkgs`, `managedMcpConfig pkgs`, `packages pkgs`, `gitHooksModule` (standalone hook lifecycle), and `shellModule` (the devenv module body both transports wire).";
  };

  config.agentic.devenvLib = {
    inherit bootstrapScript managedMcpConfig projectConfigFor projectFiles;
    gitHooksModule = import ../_git-hooks/devenv.nix;
    # Workflow CLIs the shell should carry: worktree setup/teardown and hook
    # diagnostics; knowledge search (the CLI
    # equivalent Pi relies on), when the consumer declares collections,
    # and `backlog` when work tracking is enabled.
    packages = pkgs:
      [(acfg.memoryPlane.lib.ignoreCheckPackage pkgs) (acfg.worktreeLib.setupScript pkgs) (acfg.worktreeLib.teardownScript pkgs) (acfg.worktreeLib.workerStartScript pkgs) (acfg.worktreeLib.removeScript pkgs) (acfg.worktreeLib.servicesScript pkgs) (import ../_git-hooks/package.nix pkgs) (import ./_outcome/package.nix {inherit pkgs;})]
      ++ lib.optional acfg.memoryPlane.namespaces.require (acfg.memoryPlane.lib.namespaceCheckPackage pkgs)
      ++ lib.optional (acfg.knowledgeSearch.collections != {}) (acfg.knowledgeSearch.lib.wrapper pkgs)
      ++ lib.optional (acfg.workTracking.prefix != null && acfg.workTracking.lib.package pkgs != null) (acfg.workTracking.lib.package pkgs);

    # The devenv module body — identical under both transports.
    shellModule = {pkgs, ...}: {
      imports = [
        (builtins.toPath "${agenticInputs.mcpServersSrc}/modules/devenv.nix")
        acfg.devenvLib.gitHooksModule
        acfg.secretScanning.lib.devenvModule
      ];
      mcp-servers = managedMcpConfig pkgs;
      files = projectFiles pkgs;
      packages = acfg.devenvLib.packages pkgs;
      enterShell = bootstrapScript pkgs;
      # One worktree setup path for ALL creators (agentic-devenv spec):
      # Claude Code's native worktrees run the SAME creator-neutral
      # setup command as coordinator-created worktrees. Wired through devenv's
      # first-party claude.code integration; takes effect when the
      # consumer enables claude.code.
      claude.code.hooks.agentic-worktree-setup = {
        hookType = "WorktreeCreate";
        name = "agentic-worktree-setup";
        command = "${acfg.worktreeLib.setupScript pkgs}/bin/workbench-worktree-setup";
      };
    };
  };
}
