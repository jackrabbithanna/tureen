"""A skill's reasons and warnings (`skills.reading`'s `Note`) in the words a person reads, one sentence each, for the
Skill Manager and `tureen skills show` (WP-296 on). The codes are English, and are what a test and a `--json` answer
hold. The facts are given as the file had them: whoever shows the words in a widget makes them plain there. The places
outside a project (`skills.places`) are named here too, for both, and a run's project (`places.PROJECT`); and how a skill
stands (`state_words`, `marks`). And, for an import (WP-307), why an archive, a skill of one, a folder or what an address on
GitHub names (WP-308) was not taken (`fault_words`), what the check of a skill found (`finding_words`, `where_words`), and
what is said of a skill waiting for review and of one installed (`offered_marks`, `kept_marks`), and of its update (WP-310:
`update_words`, `pinned_words`). And what is said of SkillsMP
(WP-309) and of a result of a search there: none is ever called safe, verified, popular or recommended. No widgets."""
import json
import time
from gettext import gettext as _, ngettext
from typing import Callable, Iterable, Mapping, Optional


# The skills a question, the note at a run's head, and a list of a project's name.
NAMED = 20
# Those named of each state of what a granted folder keeps, which is a row's few lines.
KEPT_NAMED = 8


def named(names: Iterable[str], most: int = NAMED) -> str:
    """Skills by name, in a person's words: the first `most` in their order, and how many more."""
    from ..cli.output import clean
    names = [clean(name) for name in names]
    said = ', '.join(names[:most])
    return _('{0} and {1} more').format(said, len(names) - most) if len(names) > most else said


def kept_words(choices: Mapping) -> str:
    """What a granted folder keeps of skills by name (`skillChoices` of `folders/list`), a sentence a state; '' for
    nothing."""
    # Translators: {0} is the names of skills, with commas between them.
    states = (('off', _('Off: {0}.')), ('always', _('Always loaded: {0}.')))
    found = [(words, [name for name, kept in choices.items() if kept == state]) for state, words in states]
    return ' '.join(words.format(named(names, KEPT_NAMED)) for words, names in found if names)


def _listed(items) -> str:
    return ', '.join(str(item) for item in items or ())


def size_words(size) -> str:
    """A file's size; what is no number, as it is."""
    from ..cli.history import size_text
    return size_text(size) if isinstance(size, int) else str(size)


def _yaml_error(facts: dict) -> str:
    if facts.get('line') is not None:
        return _('The header of SKILL.md is not valid YAML, at line {0}: {1}').format(facts['line'],
                                                                                        facts.get('problem', ''))
    return _('The header of SKILL.md is not valid YAML: {0}').format(facts.get('problem', ''))


# Each code of `reading.REASONS` and `reading.WARNINGS`, and `places.REPLACED`, and its words from its facts.
WORDS: dict[str, Callable[[dict], str]] = {
    # Why a folder holds no skill.
    'no_folder': lambda facts: _('This folder does not exist.'),
    'not_a_folder': lambda facts: _('This is not a folder.'),
    'no_file': lambda facts: _('This folder has no SKILL.md.'),
    'file_is_folder': lambda facts: _('SKILL.md here is a folder, not a file.'),
    'file_is_special': lambda facts: _('SKILL.md here is a device, a pipe or a socket, not a file.'),
    'link_out': lambda facts: _('SKILL.md is a link that leads out of the skill’s folder, to {0}.').format(
        facts.get('target', '')),
    'unreadable': lambda facts: _('The skill cannot be read: {0}.').format(facts.get('error', '')),
    'no_header': lambda facts: _('SKILL.md does not begin with a header: its first line is not ---.'),
    'header_unclosed': lambda facts: _('The header of SKILL.md has no closing --- line.'),
    'header_too_long': lambda facts: _('The header of SKILL.md is longer than 8,192 characters.'),
    'header_too_deep': lambda facts: _('The header of SKILL.md is nested too deeply to read.'),
    'yaml_error': _yaml_error,
    'header_value': lambda facts: _('The header of SKILL.md holds a value that cannot be read: {0}').format(
        facts.get('problem', '')),
    'header_not_map': lambda facts: _('The header of SKILL.md does not hold named fields.'),
    'no_description': lambda facts: _('The skill has no description.'),
    'description_empty': lambda facts: _('The skill’s description is empty.'),
    'description_not_text': lambda facts: _('The skill’s description is not text.'),
    'name_refused': lambda facts: _('The skill’s name holds {0}, a character a name may not hold.').format(
        facts.get('character', '')),
    'folder_name_refused': lambda facts: _('The folder’s name holds {0}, a character a name may not hold.').format(
        facts.get('character', '')),
    'no_usable_name': lambda facts: _('The skill has no usable name: neither its name nor its folder’s name, {0}, is '
                                      'one a skill may have.').format(facts.get('folder', '')),
    'replaced': lambda facts: _('This is a skill that was replaced. It can be moved to the trash.'),
    # What a skill read carries.
    'lowercase_file': lambda facts: _('The file is named skill.md, not SKILL.md.'),
    'not_utf8': lambda facts: _('SKILL.md holds bytes that are not UTF-8; they were replaced.'),
    'file_too_long': lambda facts: _('SKILL.md is {0}; only its first 256 KiB were read.').format(
        size_words(facts.get('size'))),
    'header_mended': lambda facts: _('The header is valid YAML only once a value that holds a colon is put in quotes, '
                                     'at line {0}.').format(_listed(facts.get('lines'))),
    'description_made_text': lambda facts: _('The description is a number, a date or a yes or no, not text; it is '
                                             'read as text.'),
    'description_hidden': lambda facts: _('Characters that cannot be seen, controls and direction marks were taken '
                                          'out of the description: {0}.').format(_listed(facts.get('characters'))),
    'description_too_long': lambda facts: _('The description is longer than 1,024 characters.'),
    'name_missing': lambda facts: _('The header has no name; the folder’s name, {0}, is used.').format(
        facts.get('used', '')),
    'name_not_text': lambda facts: _('The name is not text; the folder’s name, {0}, is used.').format(
        facts.get('used', '')),
    'name_empty': lambda facts: _('The name is empty; the folder’s name, {0}, is used.').format(facts.get('used', '')),
    'name_too_long': lambda facts: _('The name is longer than 64 characters; the folder’s name, {0}, is used.').format(
        facts.get('used', '')),
    'name_uppercase': lambda facts: _('The name has capital letters; the folder’s name, {0}, is used.').format(
        facts.get('used', '')),
    'name_characters': lambda facts: _('The name holds characters other than letters, digits and hyphens; the '
                                       'folder’s name, {0}, is used.').format(facts.get('used', '')),
    'name_hyphen_end': lambda facts: _('The name begins or ends with a hyphen; the folder’s name, {0}, is '
                                       'used.').format(facts.get('used', '')),
    'name_double_hyphen': lambda facts: _('The name has two hyphens in a row; the folder’s name, {0}, is '
                                          'used.').format(facts.get('used', '')),
    'name_not_folder': lambda facts: _('The name {0} is not the folder’s name, {1}.').format(
        facts.get('name', ''), facts.get('folder', '')),
    'compatibility_not_text': lambda facts: _('The compatibility field is not text.'),
    'compatibility_too_long': lambda facts: _('The compatibility field is longer than 500 characters.'),
    'license_not_text': lambda facts: _('The license field is not text.'),
    'metadata_not_map': lambda facts: _('The metadata field does not hold named values; it is left out.'),
    'metadata_not_text': lambda facts: _('Values of the metadata field that are not text are read as text: '
                                         '{0}.').format(_listed(facts.get('keys'))),
    'unknown_fields': lambda facts: _('The header has fields the standard does not have, kept to be shown and acted '
                                      'on by nothing: {0}.').format(_listed(facts.get('fields'))),
    'field_too_long': lambda facts: _('The value of {0} is too long to keep, and is left out.').format(
        _listed(facts.get('fields'))),
}


def _again(facts: dict) -> str:
    if facts.get('other') in (None, facts.get('file')):
        return _('It holds two files of one name: {0}.').format(facts.get('file', ''))
    return _('It holds two names that are the same but for the case of their letters, or of a file and a folder: {0} and '
             '{1}.').format(facts['other'], facts.get('file', ''))


def clock_words(seconds: float) -> str:
    """A time of today, in seconds since 1970, by this computer's clock."""
    return time.strftime('%H:%M', time.localtime(seconds))


def again_words(facts: Mapping) -> str:
    """When GitHub's hour of questions ends; '' where it did not say."""
    if facts.get('reset') is None:
        return ''
    # Translators: {0} is a time of the day, such as 14:32.
    return _('It answers again at {0}.').format(clock_words(facts['reset']))


def _hour_over(facts: dict) -> str:
    said = _('GitHub answers about 60 questions an hour for one address with no key, and those are used up.')
    return ' '.join(filter(None, (said, again_words(facts))))


def _skillsmp(facts: dict, words: str) -> str:
    # Translators: {0} is a sentence of Tureen's, {1} what the site SkillsMP answered, in its own words.
    return _('{0} SkillsMP says: {1}').format(words, facts['said']) if facts.get('said') else words


def moment_words(seconds: float) -> str:
    """A time that may not be today, in seconds since 1970, by this computer's clock: the date is said where it is not."""
    then = time.localtime(seconds)
    return clock_words(seconds) if then[:3] == time.localtime()[:3] else time.strftime('%Y-%m-%d %H:%M', then)


def _limit(facts: dict) -> str:
    said = _('SkillsMP takes no more searches for now: its limit is reached.')
    if facts.get('ends') is None:
        said += ' ' + _('SkillsMP does not say when it ends.')
    else:
        # Translators: {0} is a time, such as 14:32, or a date and a time.
        said += ' ' + _('It ends at {0}.').format(moment_words(facts['ends']))
    return _skillsmp(facts, said)


def _pause(facts: dict) -> str:
    seconds = facts.get('seconds', 0)
    return ngettext('GitHub asks for a pause: try again in {0} second.', 'GitHub asks for a pause: try again in {0} seconds.',
                    seconds).format(seconds)


def _no_skill_there(facts: dict) -> str:
    # Translators: {0} is the path of a folder in a repository.
    said = _('There is no skill in {0}: no folder there has a SKILL.md.').format(facts.get('path', ''))
    folders = facts.get('folders')
    if not folders:
        return said
    there = ', '.join(folders)
    if facts.get('more'):
        there = _('{0} and {1} more').format(there, facts['more'])
    # Translators: {0} is the paths of folders, with commas between them.
    return said + ' ' + _('The repository holds skills in: {0}.').format(there)


# Why an archive, or one skill of it, was not taken (`skills.unpacking`, and the names of what it holds), and why a folder
# was not packed (`skills.packing`), or a skill not fetched from GitHub (`skills.github`): each code, and its words from its
# facts.
FAULTS: dict[str, Callable[[dict], str]] = {
    # The archive.
    'not_zip': lambda facts: _('This is not a zip archive.'),
    'damaged_zip': lambda facts: _('This zip archive is damaged and cannot be read.'),
    'spans_disks': lambda facts: _('This zip archive is one part of several.'),
    'archive_too_large': lambda facts: _('This archive is larger than 50 MiB.'),
    'too_many_entries': lambda facts: _('This archive holds more than 10,000 files and folders, or too many long names.'),
    'entry_absolute': lambda facts: _('This archive holds a full path, which would be written outside its folder: '
                                      '{0}').format(facts.get('name', '')),
    'entry_leads_out': lambda facts: _('This archive holds a path with “..” in it, which could lead outside its folder: '
                                       '{0}').format(facts.get('name', '')),
    'entry_backslash': lambda facts: _('This archive holds a name with a backslash in it: {0}').format(
        facts.get('name', '')),
    'entry_control': lambda facts: _('This archive holds a name with a control character in it: {0}').format(
        facts.get('name', '')),
    'zip_locked': lambda facts: _('This archive is locked with a password.'),
    'no_skill': lambda facts: _('This archive holds no skill: no folder in it has a SKILL.md.'),
    # A skill of it.
    'link': lambda facts: _('It holds a link: {0}.').format(facts.get('file', '')),
    'special': lambda facts: _('It holds a device, a pipe or a socket: {0}.').format(facts.get('file', '')),
    'locked': lambda facts: _('A file of it is locked with a password: {0}.').format(facts.get('file', '')),
    'packed': lambda facts: _('A file of it is packed in a way Tureen does not read: {0}.').format(facts.get('file', '')),
    'damaged': lambda facts: _('A file of it is damaged: {0}.').format(facts.get('file', '')),
    'too_many_files': lambda facts: _('It holds more than 256 files; the first past that is {0}.').format(
        facts.get('file', '')),
    'too_many_folders': lambda facts: _('It holds more than 256 folders, or folders more than 32 deep: {0}.').format(
        facts.get('file', '')),
    'file_too_large': lambda facts: _('A file of it is larger than 1 MiB: {0}.').format(facts.get('file', '')),
    'skill_too_large': lambda facts: _('Its files are larger than 8 MiB in all; the first past that is {0}.').format(
        facts.get('file', '')),
    'same_name': _again,
    'not_written': lambda facts: _('A file of it could not be written: {0}: {1}.').format(
        facts.get('file', ''), facts.get('error', '')),
    'name_reserved': lambda facts: _('Its name, {0}, begins with tureen-, which is kept for Tureen’s built-in '
                                     'skills.').format(facts.get('name', '')),
    'name_twice': lambda facts: _('Another skill of this archive has the same name, {0}.').format(facts.get('name', '')),
    'unpacks_too_large': lambda facts: _('This archive unpacks to more than 64 MiB; this skill was not unpacked.'),
    'held_too_large': lambda facts: _('Too much is waiting for review. Install or close some, then choose this archive '
                                      'again.'),
    # A folder.
    'pack_link': lambda facts: _('This folder holds a link, which Tureen does not import: {0}.').format(
        facts.get('file', '')),
    'pack_special': lambda facts: _('This folder holds a device, a pipe or a socket: {0}.').format(facts.get('file', '')),
    'pack_name': lambda facts: _('This folder holds a name that is not UTF-8: {0}.').format(facts.get('file', '')),
    'pack_too_many': lambda facts: _('This folder holds more than 5,000 files or folders.'),
    'pack_too_deep': lambda facts: _('This folder holds folders more than 64 deep: {0}.').format(facts.get('file', '')),
    'pack_too_large': lambda facts: _('This folder holds more than 50 MiB.'),
    'pack_unreadable': lambda facts: _('{0} cannot be read: {1}.').format(facts.get('file', ''), facts.get('error', '')),
    # An address on GitHub, as it was given.
    'github_form': lambda facts: _('This is not the address of a repository on GitHub. Give one such as '
                                   'https://github.com/owner/repo, or owner/repo.'),
    'github_path': lambda facts: _('This does not say which part is the repository. Give the full address, which begins with '
                                   'https://github.com/.'),
    'github_ssh': lambda facts: _('Tureen fetches over HTTPS: give the repository’s address on github.com.'),
    'github_host': lambda facts: _('Tureen fetches skills from GitHub alone in this version, and not from {0}.').format(
        facts.get('host', '')),
    'github_gist': lambda facts: _('This is a gist. Tureen fetches skills from repositories alone.'),
    'github_page': lambda facts: _('This page of GitHub is no repository, no folder of one and no SKILL.md.'),
    # What GitHub said of it.
    # Translators: {0} is a repository's name, as owner/repo.
    'github_repository': lambda facts: _('GitHub has no repository {0}, or it is private: Tureen reads public repositories '
                                         'alone.').format(facts.get('repository', '')),
    # Translators: {0} is a repository's name, {1} a branch's, a tag's or a commit's.
    'github_ref': lambda facts: _('{0} has no branch, tag or commit {1}.').format(
        facts.get('repository', ''), facts.get('ref', '')),
    # Translators: {0} is a repository's name, {1} the end of the address that was given.
    'github_rest': lambda facts: _('No branch or tag of {0} begins {1}.').format(
        facts.get('repository', ''), facts.get('rest', '')),
    'github_no_skill': lambda facts: _('This repository holds no skill: no folder in it has a SKILL.md.'),
    'github_path_no_skill': _no_skill_there,
    'github_too_many': lambda facts: _('This repository holds too many files to list. Give the address of the skill’s own '
                                       'folder in it.'),
    'submodule': lambda facts: _('It holds another repository, which Tureen does not fetch: {0}.').format(
        facts.get('file', '')),
    'github_size': lambda facts: _('GitHub sent a file whose size is not what it said: {0}.').format(facts.get('file', '')),
    # GitHub not answering, or not as it should.
    'github_hour': _hour_over,
    'github_pause': _pause,
    # Translators: {0} is the name of a computer of GitHub's.
    'github_unreached': lambda facts: _('GitHub cannot be reached: {0} did not answer.').format(facts.get('name', '')),
    'github_certificate': lambda facts: _('{0} could not prove that it is GitHub: its certificate is not trusted.').format(
        facts.get('name', '')),
    'github_local': lambda facts: _('{0} leads to an address of this computer or its network, which is not GitHub’s.').format(
        facts.get('name', '')),
    'github_slow': lambda facts: _('GitHub was too slow: {0} did not answer in time.').format(facts.get('name', '')),
    'github_late': lambda facts: _('Fetching from GitHub took too long and was ended.'),
    'github_elsewhere': lambda facts: _('GitHub sent the request on to {0}, which is not one of GitHub’s names Tureen fetches '
                                        'from.').format(facts.get('host', '')),
    # Translators: {0} is the name of a computer of GitHub's, {1} a number such as 502.
    'github_answered': lambda facts: _('{0} refused the request, with the code {1}.').format(
        facts.get('name', ''), facts.get('status', '')),
    # A search of SkillsMP (`skills.skillsmp`), each with what SkillsMP said after it where it said anything.
    'skillsmp_empty': lambda facts: _('Type the words to search for.'),
    'skillsmp_long': lambda facts: _('SkillsMP takes 200 characters of words at most.'),
    'skillsmp_words': lambda facts: _skillsmp(facts, _('SkillsMP did not take these words.')),
    'skillsmp_token': lambda facts: _skillsmp(facts, _('SkillsMP refused the token.')),
    'skillsmp_asks': lambda facts: _skillsmp(facts, _('SkillsMP asks for a token for this.')),
    'skillsmp_moved': lambda facts: _skillsmp(facts, _('SkillsMP’s search has moved; this version of Tureen does not know its '
                                                       'new place.')),
    'skillsmp_limit': _limit,
    'skillsmp_down': lambda facts: _skillsmp(facts, _('SkillsMP is not answering now (code {0}).').format(facts.get('status'))),
    'skillsmp_answered': lambda facts: _skillsmp(facts, _('SkillsMP refused the search, with the code {0}.').format(
        facts.get('status'))),
    'skillsmp_elsewhere': lambda facts: _('SkillsMP sent the request elsewhere, which Tureen does not follow.'),
    'skillsmp_form': lambda facts: _('SkillsMP answered in a form Tureen does not know.'),
    'skillsmp_large': lambda facts: _('SkillsMP sent more than Tureen takes for one page of results.'),
    'skillsmp_unreached': lambda facts: _('SkillsMP cannot be reached: skillsmp.com did not answer.'),
    'skillsmp_slow': lambda facts: _('SkillsMP was too slow: skillsmp.com did not answer in time.'),
    'skillsmp_certificate': lambda facts: _('skillsmp.com could not prove that it is SkillsMP: its certificate is not trusted.'),
    'skillsmp_local': lambda facts: _('skillsmp.com leads to an address of this computer or its network, which is not '
                                      'SkillsMP’s.'),
    'github_unclear': lambda facts: _('{0} gave an answer Tureen does not understand.').format(facts.get('name', '')),
}


def fault_words(code: str, facts: Mapping) -> str:
    """Why an archive, a skill of one or a folder was not taken, in words: `FAULTS`, or the reader's own reasons
    (`WORDS`); the code, for one these do not know. The file named may be another's text (see the module)."""
    words = FAULTS.get(code) or WORDS.get(code)
    return words(dict(facts or {})) if words is not None else code


def note_words(note) -> str:
    """A reason or a warning (`reading.Note`) in words; its code, for one these do not know."""
    return fault_words(note.code, note.facts)


def _found(facts: dict) -> str:
    return _listed(facts.get('found'))


def _hidden(facts: dict) -> str:
    count = facts.get('count', 0)
    return ngettext('It holds {0} character that cannot be seen: {1}.', 'It holds {0} characters that cannot be seen: {1}.',
                    count).format(count, _found(facts))


def _first(facts: dict, key: str) -> str:
    """The names a finding gives, and how many more there are."""
    given = [str(name) for name in facts.get(key) or ()]
    more = facts.get('count', 0) - len(given)
    said = ', '.join(given)
    return _('{0} and {1} more').format(said, more) if more > 0 else said


def _unfinished(facts: dict) -> str:
    count = facts.get('count', 0)
    return ngettext('The check did not finish: {0} file was not read.', 'The check did not finish: {0} files were not read.',
                    count).format(count)


def _outside(facts: dict) -> str:
    count = facts.get('count', 0)
    return ngettext('It names {0} address outside this computer.', 'It names {0} addresses outside this computer.',
                    count).format(count)


# Each code of `check.WARNINGS` and `check.NOTES`, and its words from its facts, the file aside (`where_words`). They say
# what is there, and never that a skill may be relied on.
FINDINGS: dict[str, Callable[[dict], str]] = {
    'hidden_characters': _hidden,
    'html_comment': lambda facts: _('It holds a comment that is not shown when the text is displayed, and that a model '
                                    'reads.'),
    'empty_room': lambda facts: _('It holds a long stretch of spaces or empty lines, which can keep what follows out of '
                                  'sight.'),
    'piped_download': lambda facts: _('It downloads something and runs it at once.'),
    'encoded_blob': lambda facts: _('It holds a long piece of encoded text, whose content cannot be read as it stands.'),
    'reads_keys': lambda facts: _('It names keys, passwords or the files they are kept in: {0}.').format(_found(facts)),
    'program': lambda facts: _('This file is a program, not text ({0}).').format(facts.get('kind', '')),
    'archive_inside': lambda facts: (
        _('This file is an archive locked with a password ({0}); what is in it was not looked at.')
        if facts.get('locked') else
        _('This file is an archive ({0}); what is in it was not looked at.')).format(facts.get('kind', '')),
    'rule_evading': lambda facts: _('It holds words that tell an agent to get round its rules: “{0}”.').format(
        '”, “'.join(map(str, facts.get('found') or ()))),
    'name_alike': lambda facts: _('Its name looks like one of Tureen’s built-in skills and is not: {0}.').format(
        _listed(facts.get('names'))),
    'long_line': lambda facts: _('It holds a line longer than 64 KiB, of which the rest was not looked at.'),
    'not_finished': _unfinished,
    'addresses': _outside,
    'unused_fields': lambda facts: _('Its header has fields Tureen does not act on: {0}.').format(_first(facts, 'fields')),
    'has_scripts': lambda facts: _('It has scripts: {0}.').format(_first(facts, 'names')),
    'not_text': lambda facts: _('This file is not UTF-8 text.'),
}


def finding_words(finding: Mapping) -> str:
    """What the check found (a finding's record, `check.Finding`), in words; its code, for one these do not know."""
    words = FINDINGS.get(finding['code'])
    return words(finding['facts']) if words is not None else finding['code']


def where_words(finding: Mapping) -> str:
    """Where a finding is: its file and the first line; '' for one of the skill itself."""
    if not finding['file'] or finding.get('line') is None:
        return finding['file']
    # Translators: {0} is a file’s name.
    return _('{0}, line {1}').format(finding['file'], finding['line'])


def check_words() -> str:
    """What the check is, said wherever what it found is."""
    return _('The check looks for a few known signs. It finds no fault with what it does not know, and it does not say a '
             'skill is safe.')


def told_by(finding: Mapping) -> tuple:
    """What tells a finding from another of a skill's earlier files, in which it may have been at another line."""
    return finding['code'], finding['file'], json.dumps(finding['facts'], sort_keys=True)


def hour_words(hour: Optional[Mapping]) -> str:
    """What is left of GitHub's hour (`github` of a preview or of a job's `errorData`), in words; '' where it is not known."""
    if hour is None:
        return ''
    count = hour['remaining']
    # Translators: {1} is a time of the day, such as 14:32.
    return ngettext('GitHub answers {0} more question before {1}.', 'GitHub answers {0} more questions before {1}.',
                    count).format(count, clock_words(hour['reset']))


def sent_words() -> str:
    """What is said before SkillsMP is searched, always."""
    return _('Your search words are sent to skillsmp.com. SkillsMP lists skills it found on GitHub and verifies none of them; '
             'Tureen checks what it can read before you install one.')


def left_words(left: Optional[Mapping]) -> str:
    """How many searches SkillsMP says are left (`left` of `skillsmp/search` and `skillsmp/status`); '' where it did not."""
    if left is None:
        return ''
    return ngettext('{0} search left today', '{0} searches left today', left['remaining']).format(left['remaining'])


def dropped_words(count: int) -> str:
    """How many results had no name to show; '' for none."""
    return ngettext('{0} result was left out: it has no name.', '{0} results were left out: they have no name.',
                    count).format(count) if count else ''


def result_words(result: Mapping) -> str:
    """Who made a result of SkillsMP's, how many stars its repository has and when it was changed, of what was said."""
    said = []
    if 'author' in result:
        # Translators: {0} is a person's or an organization's name.
        said.append(_('by {0}').format(result['author']))
    if 'stars' in result:
        # Translators: the stars people gave a repository on GitHub.
        said.append(ngettext('{0} star', '{0} stars', result['stars']).format(result['stars']))
    if 'updated' in result:
        # Translators: {0} is a date, such as 2026-11-02.
        said.append(_('updated {0}').format(result['updated']))
    return ' · '.join(said)


def short_commit(commit: str) -> str:
    """A commit as GitHub's own pages name it."""
    return commit[:7]


def source_words(source: Mapping, short: bool = False) -> str:
    """Where an installed skill came from (`source` of `skills/get`), in words; its kind, for one these do not know. `short`, a
    commit by its first characters, after the branch or the tag."""
    via = source.get('via')
    if via is not None:
        origin = source_words({key: value for key, value in source.items() if key != 'via'}, short)
        # Translators: {0} is where a skill came from; {1} is the address of the page that listed it.
        return _('{0}. Listed by SkillsMP: {1}').format(origin, via['page']) if 'page' in via else \
            _('{0}. Listed by SkillsMP.').format(origin)
    if source['kind'] == 'github':
        place = ', '.join(filter(None, (repository(source), source['path'])))
        if source['refKind'] == 'commit':
            # Translators: {0} is a repository's address and a folder's path in it, {1} a commit.
            return _('{0}, at {1}').format(place, short_commit(source['commit']) if short else source['commit'])
        # Translators: a branch or a tag of a repository; {0} is its name.
        kind = _('tag {0}') if source['refKind'] == 'tag' else _('branch {0}')
        if short:
            return _('{0}, at {1}').format(f'{place}, {kind.format(source["ref"])}', short_commit(source['commit']))
        # Translators: {0} is a repository's address and a folder's path in it, {1} a commit, {2} the branch or tag it was.
        return _('{0}, at {1} ({2})').format(place, source['commit'], kind.format(source['ref']))
    if source['kind'] == 'session':
        # Translators: {0} is the title of a conversation with an agent.
        return _('Made in Tureen, in the session {0}').format(source['title']) if source.get('title') else _('Made in Tureen')
    # Translators: {0} is the name of a zip file.
    said = {'zip': _('The zip {0}'),
            # Translators: {0} is the name of a folder.
            'folder': _('The folder {0}')}.get(source['kind'])
    return said.format(source.get('name', '')) if said is not None else source['kind']


def pinned(source: Optional[Mapping]) -> bool:
    """Whether a skill was taken at a tag or a commit, and stays there."""
    return source is not None and source.get('refKind') in ('tag', 'commit')


def _pin(source: Mapping) -> str:
    return short_commit(source['commit']) if source['refKind'] == 'commit' else source['ref']


def pinned_words(name: str, source: Mapping) -> str:
    """Why a skill taken at a tag or a commit is not checked for an update, nor updated."""
    # Translators: {0} is the name of a skill, {1} a tag or a commit.
    return _('{0} is pinned at {1}. To move it, add it again from its address.').format(name, _pin(source))


def update_state_words(skill: Mapping) -> str:
    """How a skill from GitHub, a row of `skills/list`, stands with its update, in a word or two."""
    source = skill['source']
    if pinned(source):
        return _('pinned at {0}').format(_pin(source))
    # Translators: of a skill, that nothing newer was found on GitHub.
    return {'update': _('update available'), 'gone': _('no longer on GitHub'), 'current': _('current')}.get(
        (skill.get('update') or {}).get('state', ''), _('not checked'))


def update_words(skill: Mapping) -> str:
    """What is known of an update of a skill Tureen installed (`skills/get`), in words, with when that was looked for; '' for
    one it did not install."""
    source, update = skill['source'], skill.get('update')
    if not source:
        return ''
    if source['kind'] == 'session':
        return _('Made in Tureen, so there is nothing to look for. Ask an agent for a new version: Tureen asks before it '
                 'replaces.')
    if source['kind'] != 'github':
        # Translators: {0} is the name of a zip file or of a folder.
        return _('Installed from {0}. To update it, add the new file or folder: Tureen asks before it replaces.').format(
            source.get('name', ''))
    if pinned(source):
        return pinned_words(skill['name'], source)
    if update is None:
        return _('Not checked for an update yet.')
    said = {'current': _('No update was found.'),
            'gone': _('It is no longer found on GitHub: the repository, the branch or the folder is not there.')}.get(update['state'])
    if said is None:
        # Translators: {0} is a commit.
        said = _('An update was found, at {0}.').format(short_commit(update.get('commit', '')))
    # Translators: {0} is a time, such as 14:32, or a date and a time.
    return said + ' ' + _('Last checked: {0}.').format(moment_words(update['checked']))


def checked_words(result: Mapping) -> str:
    """What a check for updates found (the result of its job), in words, with why some skills were not asked about."""
    count = result['updates']
    said = ngettext('{0} update found.', '{0} updates found.', count).format(count) if count else _('No updates found.')
    return ' '.join(filter(None, (said, result.get('message'))))


def repository(source: Mapping) -> str:
    """The address of the repository a skill came from, of a `source` of GitHub's."""
    return f'github.com/{source["owner"]}/{source["repo"]}'


# The places other programs and an administrator keep skills in, which are their paths in every language.
PATHS = {'agents': '~/.agents/skills', 'claude': '~/.claude/skills', 'codex': '~/.codex/skills',
         'system': '/etc/codex/skills'}


def place_state_words(state: str) -> str:
    """Why nothing was read of a place (`skills.places.STATES`), in words; its code, for one these do not know."""
    return {'missing': _('This folder does not exist.'), 'not_a_folder': _('This is not a folder.'),
            'unreadable': _('This folder cannot be read.'),
            'not_absolute': _('This is not a full path, nor one that begins with ~.')}.get(state, state)


def left_out_words(project: Mapping) -> list:
    """What of a project's skills is not offered to a run and why, a sentence each: `hidden`, `reserved`, `above` and `cut`
    of what was found (`skills.project.Project`), as a run's list keeps them and `skills/list` gives them."""
    said = []
    if project['hidden']:
        # Translators: {0} is the names of skills, with commas between them.
        said.append(_('Hidden by a skill of the same name nearer the working folder: {0}.').format(named(project['hidden'])))
    if project['reserved']:
        # Translators: {0} is the names of skills, with commas between them.
        said.append(_('Left out of the project’s, as the names are kept for Tureen’s built-in skills: {0}.').format(
            named(project['reserved'])))
    if project['above']:
        said.append(ngettext('{0} folder farther up was not looked in for skills.',
                             '{0} folders farther up were not looked in for skills.', project['above']).format(
                                 project['above']))
    if project['cut']:
        from .project import SKILLS_MOST
        said.append(_('Some of the project’s skills were not read: there are more than {0}, or reading them took too '
                      'long.').format(SKILLS_MOST))
    return said


def switch_words(project: Mapping) -> str:
    """What the switch of a project's folder says of its skills, from `skills/list`'s `project`."""
    said = {'yes': _('Runs in {0} are offered the skills of its project.'),
            'ask': _('A run in {0} asks first whether to read the skills of its project.'),
            'no': _('Runs in {0} do not read the skills of its project.')}[project['state']]
    return said.format(project['grant'])


def doubled(skill: Mapping) -> bool:
    """Whether a skill, a row of `skills/list`, is a second folder of its name in its place, which is never on."""
    hidden = skill['hiddenBy']
    return hidden is not None and (hidden['place'], hidden.get('path')) == (skill['place'], skill.get('path'))


def marks(skill: Mapping) -> list:
    """What there is to say of a skill, a row of `skills/list`, beside on or off; nothing of what is null, which was not
    looked at."""
    made = []
    if skill['reserved']:
        made.append(_('name kept for Tureen’s built-in skills'))
    if skill['hiddenBy'] is not None:
        made.append(_('hidden by another folder of this name in the same place') if doubled(skill)
                    else _('hidden by {0}').format(place_words(skill['hiddenBy'])))
    if skill['changed']:
        made.append(_('changed'))
    if skill['hasScripts']:
        made.append(_('has scripts, which may run') if skill['scriptsAllowed']
                    else _('has scripts, which may not run'))
    return made


def kept_marks(skill: Mapping) -> list:
    """What there is to say of a skill Tureen installed, a row of `skills/list`, beside `marks`: where it came from, that it
    has an update, is pinned or is on GitHub no longer, and that its files are no longer those installed."""
    made = []
    if skill['source']:
        made.append(_('made in Tureen') if skill['source']['kind'] == 'session' else
                    _('from a folder') if skill['source']['kind'] == 'folder'
                    # Translators: {0} is the name of a zip file, or the address of a repository.
                    else _('from {0}').format(repository(skill['source']) if skill['source']['kind'] == 'github'
                                              else skill['source'].get('name', '')))
    if pinned(skill['source']):
        # Translators: {0} is a tag or a commit.
        made.append(_('pinned at {0}').format(_pin(skill['source'])))
    else:
        made += {'update': [_('update available')], 'gone': [_('no longer on GitHub')]}.get(
            (skill.get('update') or {}).get('state', ''), [])
    if skill['changedSinceInstall']:
        made.append(_('changed since it was installed'))
    return made


def written_lines(shown: Mapping) -> list:
    """What installing a skill an agent wrote would do, a sentence each, by what its question keeps of it
    (`agent.create_skill.KEY`): that it is new, or which one it replaces, and those elsewhere it would hide."""
    old, made = shown['replaces'], []
    if old is None:
        made.append(_('A new skill.'))
    else:
        # Translators: {0} is the title of a conversation with an agent.
        made.append(_('It replaces the one made in the session {0}.').format(old['title']) if old['title']
                    else _('It replaces the one made in Tureen.'))
        if old['changedSinceInstall']:
            made.append(_('The one in your library was changed since it was installed.'))
        made.append(_('The one in your library is moved to the trash. It keeps its switch: it stays on.') if old['on'] else
                    _('The one in your library is moved to the trash. It keeps its switch: it stays off.'))
        if not old['compared']:
            made.append(_('Not every file of the two could be compared.'))
        elif not (old['added'] or old['removed'] or old['changed']):
            made.append(_('Its files are the same.'))
    return made + [_('It would hide the one in {0}.').format(place_words(place)) for place in shown['hides']]


def written_changes(shown: Mapping) -> list:
    """The files a replacement by a skill an agent wrote adds, removes and changes: (what of them, their names) each, those
    not named counted last."""
    old = shown['replaces']
    if old is None:
        return []
    made = [(title, old[kind]) for title, kind in (
        (_('Files added'), 'added'), (_('Files removed'), 'removed'), (_('Files changed'), 'changed')) if old[kind]]
    return made + ([(_('and {0} more').format(old['more']), [])] if old['more'] else [])


def offered_marks(skill: Mapping, scripts: bool = False) -> list:
    """What there is to say of a skill waiting for review, a row of `skills/unpack`; `scripts`, that the person let them run."""
    made, warnings = [], skill['findings']['warnings']
    if warnings:
        made.append(ngettext('{0} warning', '{0} warnings', warnings).format(warnings))
    if skill['hasScripts']:
        made.append(_('has scripts'))
        if scripts:
            made.append(_('scripts allowed'))
    if skill['replaces'] is not None:
        made.append(_('replaces the one in your library'))
    # Translators: {0} is a place skills are kept in, as ~/.claude/skills.
    return made + [_('would hide the one in {0}').format(place_words(place)) for place in skill['hides']]


def state_words(skill: Mapping, asked: bool = False) -> str:
    """Whether a skill is on; `asked`, that it is a project's a run asks about first."""
    return _('On') if skill['on'] else _('Ask') if asked else _('Off')


def place_words(place: Mapping) -> str:
    """A place in words, from any record of the engine's that names one (`place`, and a further folder's `path`): a
    further folder is its path; a code these do not know, itself."""
    code = place['place']
    if code == 'library':
        return _('Tureen’s library')
    if code == 'builtin':
        return _('Built in')
    if code == 'project':
        return _('The project')
    return str(place.get('path') or code) if code == 'folder' else PATHS.get(code, code)
