# Offline: real Git, PATH-faked Herdr, a scripted worker; real worker-start,
# removal barrier and outcome CLIs. No Cotal, tracker, model or network.
{...}: {
  perSystem = {pkgs, ...}: let
    setup = pkgs.writeScriptBin "workbench-worktree-setup" ''
      #!${pkgs.python3}/bin/python3
      import json, sys
      if sys.argv[1] == "--check":
          print(json.dumps({"status": "ok", "code": 0, "digest": "a" * 64, "record": {"services": {}}}))
    '';
    workbench = (import ../registry/_workbench/package.nix pkgs).override {
      setupScript = setup;
      workerStartScript = (import ../registry/_worker-start.nix pkgs).override {setupScript = setup;};
    };
  in {
    checks.workbench-cli =
      pkgs.runCommand "workbench-cli-fixtures" {
        nativeBuildInputs = [pkgs.python3 pkgs.git];
      } ''
        export PYTHONDONTWRITEBYTECODE=1
        python3 ${../registry/_workbench}/test_workbench.py ${workbench}/bin/workbench
        touch "$out"
      '';
  };
}
