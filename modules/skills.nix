# Agent skills (Agent Skills format): canonical SKILL.md bodies rendered
# into `.claude/skills/<name>/SKILL.md`, with a `.agents/skills/<name>`
# wrapper pointing at it for harnesses that discover the Agent Skills
# location (Pi, Codex). Like AGENTS.md, the rendered files are COMMITTED
# and drift-checked, so every harness and forge view sees the same
# skills without a shell.
#
# Documentation guidance is on by default. Work tracking and memory
# join the library when their respective capabilities are enabled.
# Consumers add their own entries to the same attrset.
{
  flake.modules.flake.agentic = {
    lib,
    config,
    ...
  }: let
    cfg = config.agentic.skills;
    acfg = config.agentic;

    skillType = lib.types.submodule ({name, ...}: {
      options = {
        canonical = lib.mkOption {
          type = lib.types.path;
          description = "Canonical SKILL.md (with name/description frontmatter) for ${name}.";
        };
        description = lib.mkOption {
          type = lib.types.str;
          description = "Short description used in the .agents/skills/${name}/SKILL.md wrapper.";
        };
        title = lib.mkOption {
          type = lib.types.str;
          default = name;
          description = "Markdown heading for the .agents wrapper.";
        };
      };
    });

    renderAgentWrapper = name: skill: ''
      ---
      name: ${name}
      description: ${builtins.toJSON skill.description}
      ---

      # ${skill.title}

      Read and follow the canonical workflow in
      `../../../.claude/skills/${name}/SKILL.md` completely.
    '';

    renderedFiles =
      lib.concatMapAttrs (name: skill: {
        ".claude/skills/${name}/SKILL.md" = builtins.readFile skill.canonical;
        ".agents/skills/${name}/SKILL.md" = renderAgentWrapper name skill;
      })
      cfg.library;
  in {
    options.agentic.skills = {
      coordination.enable = lib.mkEnableOption "Herdr worktree, coordinator merge and worker rebase skills";
      writingHumanReadableDocs.enable = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Include the writing-human-readable-docs skill for Markdown documentation.";
      };

      library = lib.mkOption {
        type = lib.types.attrsOf skillType;
        default = {};
        description = "Skills rendered into .claude and .agents skill directories.";
      };

      selfPath = lib.mkOption {
        type = lib.types.path;
        default = acfg.instructions.selfPath;
        defaultText = lib.literalExpression "config.agentic.instructions.selfPath";
        description = "Committed source tree the drift check compares against.";
      };

      driftCheck = lib.mkOption {
        type = lib.types.bool;
        default = true;
        description = "Enforce committed-vs-rendered skill drift checks.";
      };

      lib = lib.mkOption {
        type = lib.types.raw;
        readOnly = true;
        description = "`renderedFiles`: repo-relative path -> text.";
      };
    };

    config = lib.mkMerge [
      {agentic.skills.lib = {inherit renderedFiles;};}

      (lib.mkIf cfg.writingHumanReadableDocs.enable {
        agentic.skills.library.writing-human-readable-docs = {
          canonical = ../skills/writing-human-readable-docs/SKILL.md;
          title = "Rules for Human-Readable Documentation";
          description = "Use only when the user’s main request is to draft, substantially rewrite, or audit human-facing technical documentation such as a README, guide, runbook, or knowledge-base article. Skip incidental doc edits, small fixes, code reviews, chat explanations, and agent instructions.";
        };
      })

      (lib.mkIf cfg.coordination.enable {
        agentic.skills.library = {
          worktree = {
            canonical = ../skills/worktree/SKILL.md;
            title = "Worktree";
            description = "Create and remove worker worktrees with Herdr and the repository lifecycle runners. Use as a coordinator when preparing or cleaning up an assigned worker checkout.";
          };
          merge = {
            canonical = ../skills/merge/SKILL.md;
            title = "Merge";
            description = "Review and serialize a worker branch merge into its assigned base, rerun checks and watch required CI. Use as a coordinator when integrating completed work.";
          };
          rebase = {
            canonical = ../skills/rebase/SKILL.md;
            title = "Rebase";
            description = "Rebase an assigned worker branch onto its explicit base, resolve conflicts and rerun checks without bypassing hooks or rewriting shared branches. Use when a worker branch needs updating.";
          };
        };
      })

      (lib.mkIf (acfg.workTracking.prefix != null) {
        agentic.skills.library.work-tracking = {
          canonical = ../skills/work-tracking/SKILL.md;
          title = "Work tracking";
          description = "Track this repository's work as Backlog.md tasks: find, shape, plan, execute and hand over work under the shared lifecycle. Use before creating, changing or finishing a task, and when work needs planning, a decision or review.";
        };
      })

      (lib.mkIf (acfg.bundle.root != null) {
        agentic.skills.library.memory = {
          canonical = ../skills/memory/SKILL.md;
          title = "Memory";
          description = "Search and curate the repository’s Open Knowledge Format (OKF) bundle. Use before design or contract changes, when explaining decisions or gotchas, and when a session uncovers knowledge worth keeping.";
        };
      })

      (lib.mkIf (cfg.library != {}) {
        perSystem = {pkgs, ...}: let
          renderedDir = pkgs.linkFarm "agent-skills" (lib.mapAttrsToList (path: text: {
              name = path;
              path = pkgs.writeText (builtins.baseNameOf path) text;
            })
            renderedFiles);
        in {
          apps.write-agent-skills.program = pkgs.writeShellApplication {
            name = "write-agent-skills";
            text = lib.concatStringsSep "\n" (lib.mapAttrsToList (path: _: ''
                mkdir -p "$(dirname ${lib.escapeShellArg path})"
                install -m 644 ${renderedDir}/${lib.escapeShellArg path} ${lib.escapeShellArg path}
                echo "wrote ${path}"
              '')
              renderedFiles);
          };

          checks = lib.mkIf cfg.driftCheck {
            agent-skills-drift =
              pkgs.runCommand "agent-skills-drift" {
                nativeBuildInputs = [pkgs.diffutils];
              } ''
                set -euo pipefail
                status=0
                ${lib.concatStringsSep "\n" (lib.mapAttrsToList (path: _: ''
                    if [ ! -f ${cfg.selfPath}/${lib.escapeShellArg path} ]; then
                      echo "MISSING: ${path} is not committed. Generate it with: nix run .#write-agent-skills"
                      status=1
                    elif ! diff -u ${cfg.selfPath}/${lib.escapeShellArg path} ${renderedDir}/${lib.escapeShellArg path}; then
                      echo "DRIFT: ${path} differs from the rendered projection. Regenerate with: nix run .#write-agent-skills"
                      status=1
                    fi
                  '')
                  renderedFiles)}
                [ "$status" = 0 ] && touch $out
              '';
          };
        };
      })
    ];
  };
}
