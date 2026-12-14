{
  lib,
  buildHomeAssistantComponent,
  home-assistant,
}:
let
  manifest = lib.importJSON ../custom_components/ssh_host/manifest.json;
  inherit (home-assistant) python3Packages;
in
buildHomeAssistantComponent {
  owner = "pschmitt";
  domain = "ssh_host";
  inherit (manifest) version;

  src = lib.fileset.toSource {
    root = ../.;
    fileset = ../custom_components;
  };

  dependencies = [
    python3Packages.asyncssh
  ];

  meta = {
    description = "Home Assistant custom component: SSH Host";
    homepage = "https://github.com/pschmitt/homeassistant-ssh-host";
    changelog = "https://github.com/pschmitt/homeassistant-ssh-host/releases";
    license = lib.licenses.gpl3Only;
    platforms = lib.platforms.linux;
  };
}
