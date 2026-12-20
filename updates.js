// Publish alongside index.html on the public release repository's GitHub Pages site.
const repository = 'fathern8092/Supernova-Custom-Releases';
const apkName = 'Supernova-Custom.apk';
const status = document.getElementById('status');
const download = document.getElementById('download');

async function check() {
  const installed = new URLSearchParams(location.hash.slice(1));
  const response = await fetch(`https://api.github.com/repos/${repository}/releases/latest`, {
    credentials: 'omit', cache: 'no-store'
  });
  if (response.status === 404) {
    status.textContent = 'No public Custom release is available.';
    return;
  }
  if (!response.ok) throw new Error('Release lookup failed');
  const release = await response.json();
  const match = /^custom-([1-9]\d*)$/.exec(release.tag_name);
  if (!match || release.draft || release.prerelease ||
      !release.assets.some(asset => asset.name === apkName && asset.state === 'uploaded' && asset.size > 0)) {
    throw new Error('Incomplete Custom release');
  }

  const latest = Number(match[1]);
  const current = installed.get('build');
  const samePackage = installed.get('variant') === 'release' && /^[1-9]\d*$/.test(current);
  if (samePackage && Number(current) >= latest) {
    status.textContent = `Your installed build ${current} is up to date. Latest public build: ${latest}.`;
    return;
  }
  if (samePackage) {
    status.textContent = `Build ${latest} is available. You have build ${current}. Download the APK, open it and confirm Update in Android.`;
  } else if (installed.get('variant') === 'dev') {
    status.textContent = `Stable build ${latest} installs beside your development build. Export your layout before switching.`;
  } else {
    status.textContent = `The latest stable release is build ${latest}. Download and open the APK to install it.`;
  }
  download.href = `https://github.com/${repository}/releases/download/${release.tag_name}/${apkName}`;
  download.hidden = false;
}

check().catch(() => {
  status.textContent = 'Could not check for an update. Try again later or open the releases list.';
});
