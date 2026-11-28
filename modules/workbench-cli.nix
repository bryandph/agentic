# Flat delegation CLI with creator-neutral defaults. Consumers that configure
# worktree setup or teardown use worktreeLib.workbenchScript instead.
{
  perSystem = {pkgs, ...}: {
    packages.workbench = import ./registry/_workbench/package.nix pkgs;
  };
}
