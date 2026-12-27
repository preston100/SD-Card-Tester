# PyInstaller build: `pyinstaller SDCardTester.spec`
import sys
mac = sys.platform == "darwin"
a = Analysis(["app.py"], datas=[("index.html", ".")], excludes=["tkinter", "PIL"])
pyz = PYZ(a.pure)
if mac:
    exe = EXE(pyz, a.scripts, exclude_binaries=True, name="SD Card Tester", console=False,
              target_arch="universal2")
    files = COLLECT(exe, a.binaries, a.datas, name="SD Card Tester")
    app = BUNDLE(files, name="SD Card Tester.app", icon="icon.png", version="1.0.0",
                 bundle_identifier="com.preston100.sdcardtester",
                 info_plist={
                     "LSMinimumSystemVersion": "12.0",
                     "NSHighResolutionCapable": True,
                     "NSRequiresAquaSystemAppearance": False,
                     "LSApplicationCategoryType": "public.app-category.utilities",
                     "NSRemovableVolumesUsageDescription":
                         "SD Card Tester writes test data to your card's free space, checks it, then deletes it.",
                 })
else:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, name="SD Card Tester", console=False, icon="icon.png")
