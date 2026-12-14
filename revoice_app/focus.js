function reportFocus() {
    const window = workspace.activeWindow;
    const valid = window && !window.desktopWindow && !window.dock;
    callDBus("io.github.revoice.Revoice.Focus", "/io/github/revoice/Revoice/Focus",
        "io.github.revoice.Revoice.Focus", "Changed",
        valid ? window.internalId.toString() : "",
        valid ? window.resourceClass.toString() : "");
}
workspace.windowActivated.connect(reportFocus);
reportFocus();
