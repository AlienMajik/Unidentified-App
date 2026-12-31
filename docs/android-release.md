# Releasing the Android app

The Android app is not in Google Play. It is built as a signed APK in Codemagic and offered on GitHub under **Releases**.
Nothing here starts by itself: the workflow `android-apk` in `codemagic.yaml` is started by hand and publishes nothing.

Versions since 1.0.0 were built this way, and install. How the checks behave when something is wrong
is tested with made-up tools (`scripts/smoke.js`).

## Once: make the signing key

Every version has to be signed with the same key. **If the file or its password is lost, nobody can update the app any more:**
people have to uninstall it, which deletes their history, and install the new one. Whoever has both can sign apps that phones
accept as updates of yours.

1. In a terminal, outside the project folder:

   ```
   keytool -genkeypair -keystore ~/unidentified-release.keystore -alias unidentified -keyalg RSA -keysize 4096 -validity 36500 -dname "CN=Unidentified"
   chmod 600 ~/unidentified-release.keystore
   ```

   It asks for a new password twice. The name after `CN=` can be read by anybody in every APK, so do not put your own there
   unless you want to.
2. Keep a copy of the file and the password in two safe places that are not this computer. Never put them into the project,
   a chat or an email.
3. In Codemagic open the team settings, where the App Store Connect key was added too: **codemagic.yaml settings** > **Code signing
   identities** > **Android keystores**. Choose the file and enter the password, the key alias `unidentified`, the same password
   again as the key password, and the reference name `unidentified_keystore`.

## For every release

1. Raise `version` in `package.json` (and the two places at the top of `package-lock.json`; `npm version 1.0.1 --no-git-tag-version`
   does both). `1.2.3` becomes version code 10203. Android installs an update only if this number is higher.
2. Run the tests, commit and push the branch.
3. In Codemagic start **Unidentified Android, signed APK for GitHub Releases** for that branch. It stops if the key is missing,
   if the APK is unsigned, signed with a debug key or a debug build, or if its name or version is not the expected one.
4. Download both files: `unidentified-<version>.apk` and `unidentified-<version>.apk.sha256`.
5. Install the APK on a phone and go through the Android part of [device-test-checklist.md](device-test-checklist.md).
6. On GitHub: **Releases** > **Draft a new release**, new tag `v<version>` on the commit that was built, attach both files.

The build runs in a private repository, because one that strangers can see must not be connected with Codemagic (top of
`codemagic.yaml`). The release belongs in the public one, on the commit with the same files.

In the first release note the SHA-256 digest of the certificate, which the build prints after `apksigner verify`. With it
anybody can check that a later APK comes from the same key.
