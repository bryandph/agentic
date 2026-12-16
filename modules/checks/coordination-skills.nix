# Default and optional skills render as Claude bodies and Agent Skills wrappers.
# Coordination skills must also avoid legacy creator and hook-bypass instructions.
{
  inputs,
  config,
  ...
}: {
  perSystem = {
    pkgs,
    system,
    ...
  }: let
    inherit (pkgs) lib;
    fixture = skills:
      inputs.flake-parts.lib.mkFlake {inherit inputs;} {
        systems = [system];
        imports = [
          config.flake.flakeModules.default
          ({config, ...}: {
            workbench.skills = skills // {driftCheck = false;};
            flake.skillsProbe = config.agentic.skills.lib.renderedFiles;
          })
        ];
      };
    enabled = fixture {coordination.enable = true;};
    disabled = fixture {
      coordination.enable = false;
      writingHumanReadableDocs.enable = false;
    };
    docs = fixture {};
    names = ["merge" "rebase" "worktree"];
    paths =
      lib.concatMap (name: [
        ".agents/skills/${name}/SKILL.md"
        ".claude/skills/${name}/SKILL.md"
      ])
      (names ++ ["writing-human-readable-docs"]);
    prohibition = "Never use `--no-verify` or any other hook or check bypass.";
    safeBody = body:
      lib.hasInfix prohibition body
      && !(lib.hasInfix "--no-verify" (lib.replaceStrings [prohibition] [""] body))
      && !(lib.hasInfix "workmux" (lib.toLower body));
    canonical = name: builtins.readFile (../../skills + "/${name}/SKILL.md");
  in {
    checks.writing-human-readable-docs = let
      name = "writing-human-readable-docs";
      body = ".claude/skills/${name}/SKILL.md";
      wrapper = ".agents/skills/${name}/SKILL.md";
    in
      assert builtins.attrNames docs.skillsProbe == [wrapper body];
      assert lib.hasInfix "../../../${body}" docs.skillsProbe.${wrapper};
      assert disabled.skillsProbe == {};
      assert !(disabled.apps.${system} ? write-agent-skills);
        pkgs.runCommand "agentic-writing-human-readable-docs" {} ''
          cd "$TMPDIR"
          ${docs.apps.${system}.write-agent-skills.program}
          cmp ${body} ${../../skills/writing-human-readable-docs/SKILL.md}
          test -f ${wrapper}
          touch $out
        '';

    checks.coordination-skills = assert builtins.attrNames enabled.skillsProbe == lib.sort builtins.lessThan paths;
    assert lib.all (name: let
      body = enabled.skillsProbe.".claude/skills/${name}/SKILL.md";
      wrapper = enabled.skillsProbe.".agents/skills/${name}/SKILL.md";
    in
      body
      == canonical name
      && lib.hasPrefix "---\nname: ${name}\ndescription:" body
      && safeBody body
      && !(lib.hasInfix "workmux" (lib.toLower wrapper))
      && !(lib.hasInfix "--no-verify" wrapper)
      && lib.hasInfix "../../../.claude/skills/${name}/SKILL.md" wrapper)
    names;
    # Guard the guard: a prohibition elsewhere cannot excuse an instruction.
    assert !(safeBody "Use --no-verify.");
    assert !(safeBody (prohibition + "\nUse --no-verify."));
    assert !(safeBody (prohibition + "\nUse workmux."));
      pkgs.runCommand "agentic-coordination-skills" {} ''
        set -euo pipefail
        cd "$TMPDIR"
        ${enabled.apps.${system}.write-agent-skills.program}
        ${lib.concatMapStringsSep "\n" (name: ''
            cmp .claude/skills/${name}/SKILL.md ${../../skills}/${name}/SKILL.md
            test -f .agents/skills/${name}/SKILL.md
          '')
          names}
        touch $out
      '';
  };
}
