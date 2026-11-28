# Keep the standalone `import ... pkgs` form. worktreeLib.workbenchScript
# overrides the siblings with consumer-configured setup, start and removal.
pkgs: let
  defaults = (pkgs.lib.evalModules {modules = [../_worktree.nix];}).config.agentic.worktreeLib;
  python = pkgs.python3.withPackages (ps: [ps.typer ps.pydantic ps.rich]);
in
  pkgs.lib.makeOverridable ({
    setupScript ? defaults.setupScript pkgs,
    workerStartScript ? defaults.workerStartScript pkgs,
    removeScript ? defaults.removeScript pkgs,
    outcomePackage ? import ../_outcome/package.nix {inherit pkgs;},
  }:
    pkgs.writeShellApplication {
      name = "workbench";
      runtimeInputs = [pkgs.git];
      text = ''
        export WORKBENCH_SETUP=${pkgs.lib.escapeShellArg "${setupScript}/bin/workbench-worktree-setup"}
        export WORKBENCH_WORKER_START=${pkgs.lib.escapeShellArg "${workerStartScript}/bin/workbench-worker-start"}
        export WORKBENCH_REMOVE=${pkgs.lib.escapeShellArg "${removeScript}/bin/workbench-worktree-remove"}
        export WORKBENCH_OUTCOME=${pkgs.lib.escapeShellArg "${outcomePackage}/bin/workbench-outcome"}
        export WORKBENCH_VERIFY=${pkgs.lib.escapeShellArg "${outcomePackage}/bin/workbench-verify"}
        export PYTHONDONTWRITEBYTECODE=1
        exec ${python}/bin/python3 ${./.}/main.py "$@"
      '';
    }) {}
