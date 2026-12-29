# SPDX-License-Identifier: GPL-3.0-or-later
"""The file the assembly check takes its distances between dies from.

A carrier's technology package may state its own. The check then uses that file
whole, with the adapter the package names beside it. A flow that has read the
package itself gives the same file as ``--assembly-rules``. What the file holds
is checked by the ADK, which reads it.
"""

from pathlib import Path


class AssemblyRulesRefused(ValueError):
    """The export cannot tell which distances hold, or two sources disagree."""


def assembly_rules_file(package, given, adapter):
    """The path for the assembly check's ``--assembly-rules``, "" for the ADK's
    own rules.

    ``package`` is the carrier package in use or None, ``given`` the option's
    value or "", ``adapter`` the interposer adapter the check runs with. Raises
    AssemblyRulesRefused, and CarrierPackageRefused for a member the package
    names and does not have.
    """
    if given and package is not None and package.has_the_adks_rules:
        raise AssemblyRulesRefused(
            "The interposer package %s (%s) says that the ADK's own rules hold for it "
            "(assembly_rules is \"adk\"), and --assembly-rules names a file: %s. With this "
            "package only the ADK's rules can be used. Leave out --assembly-rules. To try other "
            "values, name a file of your own in assembly_rules in a copy of the package."
            % (package.id, package.root, given))
    content = _content(given) if given else None
    if package is None or not package.states_assembly_rules:
        return given
    own = package.member("assembly_rules", "path")
    if given and content != Path(own).read_bytes():
        raise AssemblyRulesRefused(
            "The interposer package %s (%s) states its own assembly rules in %s, and "
            "--assembly-rules names a file with other content: %s. With this package only "
            "its own file can be used. Leave out --assembly-rules. To try other values, "
            "change the file in a copy of the package."
            % (package.id, package.root, package.manifest["assembly_rules"]["path"], given))
    if adapter != package.interposer_adapter:
        raise AssemblyRulesRefused(
            "The interposer package %s states its own distances for its adapter %s, and the "
            "adapter in use is %s. The two belong together. Use the adapter %s."
            % (package.id, package.interposer_adapter, adapter, package.interposer_adapter))
    return given or own


def _content(path):
    try:
        return Path(path).read_bytes()
    except OSError as exc:
        raise AssemblyRulesRefused(
            "The assembly rules file %s cannot be read: %s. No other values were used in its "
            "place. Check the path given to --assembly-rules."
            % (path, exc.strerror or exc)) from exc
