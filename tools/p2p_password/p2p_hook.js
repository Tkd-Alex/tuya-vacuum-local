// Frida hook: capture the Tuya P2P password of a device.
//
// The Tuya/Smart Life app authenticates the P2P session with
//   md5(p2p_password + "||" + local_key)
// computed with java.security.MessageDigest right after it fetched the RTC
// configuration from the cloud. We look at every MD5 input and keep the ones
// shaped like "<8 hex chars>||<16 chars>". Class names inside the app are
// obfuscated and change between versions, so only stable classes are hooked:
// java.security.MessageDigest and the JNI wrapper ThingP2PSDK (optional, used
// to verify the result and learn which device it belongs to).
//
// Output lines start with a tag so the Python wizard can parse them:
//   P2PREADY|            hooks installed
//   P2PPW|{json}         candidate {pw, key}
//   P2PDEV|{json}        P2P connect to {dev}
//   P2PAUTH|{json}       {hash} sent by the app to authenticate the session
//   P2PINFO|text         diagnostics

'use strict';

const RE = /^([0-9a-fA-F]{8})\|\|(.{16})$/;

function emit(tag, obj) {
  console.log(tag + '|' + (typeof obj === 'string' ? obj : JSON.stringify(obj)));
}

function bytesToAscii(bytes) {
  let s = '';
  for (let i = 0; i < bytes.length; i++) s += String.fromCharCode(bytes[i] & 0xff);
  return s;
}

function check(md, bytes) {
  try {
    if (bytes === null || bytes.length < 20 || bytes.length > 40) return;
    if (('' + md.getAlgorithm()).toUpperCase() !== 'MD5') return;
    const m = RE.exec(bytesToAscii(bytes));
    if (m) emit('P2PPW', { pw: m[1], key: m[2] });
  } catch (e) {
    // never break the app
  }
}

function hookDigest() {
  const MD = Java.use('java.security.MessageDigest');
  MD.digest.overload('[B').implementation = function (b) {
    check(this, b);
    return this.digest(b);
  };
  MD.update.overload('[B').implementation = function (b) {
    check(this, b);
    return this.update(b);
  };
}

function hookP2P(attempt) {
  try {
    const S = Java.use('com.thingclips.smart.p2p.p2psdk.ThingP2PSDK');
    ['connect', 'connectV3'].forEach(function (name) {
      if (!S[name]) return;
      S[name].overloads.forEach(function (ov) {
        ov.implementation = function () {
          try { emit('P2PDEV', { dev: '' + arguments[0] }); } catch (e) {}
          return ov.apply(this, arguments);
        };
      });
    });
    S.sendAuthorizationInfo.overloads.forEach(function (ov) {
      ov.implementation = function () {
        try { emit('P2PAUTH', { user: '' + arguments[3], hash: '' + arguments[4] }); } catch (e) {}
        return ov.apply(this, arguments);
      };
    });
    emit('P2PINFO', 'ThingP2PSDK hooked');
  } catch (e) {
    // The P2P SDK class may be loaded later (when a device panel opens).
    if (attempt < 60) {
      setTimeout(function () { Java.perform(function () { hookP2P(attempt + 1); }); }, 2000);
    } else {
      emit('P2PINFO', 'ThingP2PSDK not found (verification disabled): ' + e);
    }
  }
}

Java.perform(function () {
  hookDigest();
  hookP2P(0);
  emit('P2PREADY', '');
});
