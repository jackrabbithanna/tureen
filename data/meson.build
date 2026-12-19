fs = import('fs')
msgfmt = find_program('msgfmt', version: '>= 0.19.7')
po_dir = meson.project_source_root() / 'po'
translation_files = files('../po/LINGUAS')
foreach line : fs.read('../po/LINGUAS').split('\n')
  foreach language : line.split('#')[0].split()
    translation_files += files('../po' / (language + '.po'))
  endforeach
endforeach

# i18n.merge_file does not track catalogs as dependencies. Explicit inputs to
# the merge targets keep installed metadata current after translation edits.
desktop_file = custom_target('desktop-translations',
        input: 'io.github.jackrabbithanna.Tureen.desktop.in',
       output: 'io.github.jackrabbithanna.Tureen.desktop',
      command: [msgfmt, '--desktop', '--template', '@INPUT@', '-d', po_dir, '-o', '@OUTPUT@'],
 depend_files: translation_files,
      install: true,
  install_dir: get_option('datadir') / 'applications'
)

# Its actions and the scheme of session links too; skipped where the program is not installed.
desktop_utils = find_program('desktop-file-validate', required: false, disabler: true)
test('Validate desktop file', desktop_utils, args: [desktop_file])

appstream_file = custom_target('appstream-translations',
        input: 'io.github.jackrabbithanna.Tureen.metainfo.xml.in',
       output: 'io.github.jackrabbithanna.Tureen.metainfo.xml',
      command: [msgfmt, '--xml', '--template', '@INPUT@', '-d', po_dir, '-o', '@OUTPUT@'],
 depend_files: translation_files,
      install: true,
  install_dir: get_option('datadir') / 'metainfo'
)

appstreamcli = find_program('appstreamcli', required: false, disabler: true)
test('Validate appstream file', appstreamcli,
     args: ['validate', '--no-net', '--explain', appstream_file])

service_conf = configuration_data()
service_conf.set('bindir', get_option('prefix') / get_option('bindir'))
configure_file(
  input: 'io.github.jackrabbithanna.Tureen.service.in',
  output: 'io.github.jackrabbithanna.Tureen.service',
  configuration: service_conf,
  install_dir: get_option('datadir') / 'dbus-1' / 'services'
)

# The desktop search's provider (`tureen search-provider`), which the bus starts by name, and the file by which GNOME
# Shell finds it. Installed whatever Tureen's switch says: GNOME's own Settings lists the provider too.
configure_file(
  input: 'io.github.jackrabbithanna.Tureen.SearchProvider.service.in',
  output: 'io.github.jackrabbithanna.Tureen.SearchProvider.service',
  configuration: service_conf,
  install_dir: get_option('datadir') / 'dbus-1' / 'services'
)
install_data('io.github.jackrabbithanna.Tureen.search-provider.ini',
             install_dir: get_option('datadir') / 'gnome-shell' / 'search-providers')

# systemd user units for the daemon's socket activation: native installs only, and enabled by nothing.
if get_option('prefix') != '/app'
  install_data('tureen.socket', install_dir: get_option('prefix') / 'lib' / 'systemd' / 'user')
  configure_file(
    input: 'tureen.service.in',
    output: 'tureen.service',
    configuration: service_conf,
    install_dir: get_option('prefix') / 'lib' / 'systemd' / 'user'
  )
endif

# The command line's completion, where each shell looks for it, and its manual page.
install_data('completions/tureen', install_dir: get_option('datadir') / 'bash-completion' / 'completions')
install_data('completions/_tureen', install_dir: get_option('datadir') / 'zsh' / 'site-functions')
install_data('completions/tureen.fish', install_dir: get_option('datadir') / 'fish' / 'vendor_completions.d')
install_man('tureen.1')

schema = files('io.github.jackrabbithanna.Tureen.gschema.xml')
install_data(schema, install_dir: get_option('datadir') / 'glib-2.0' / 'schemas')
# Compiled into the build directory too, where the test runner points GSETTINGS_SCHEMA_DIR.
gnome.compile_schemas(build_by_default: true, depend_files: schema)

compile_schemas = find_program('glib-compile-schemas', required: false, disabler: true)
test('Validate schema file', compile_schemas,
     args: ['--strict', '--dry-run', meson.current_source_dir()])

subdir('icons')
