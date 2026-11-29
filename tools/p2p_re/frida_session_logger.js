// Frida logger for the Tuya app's P2P stack (research tool).
//
//   frida -D <serial> -p $(adb shell pidof com.tuya.smart) -l frida_session_logger.js > session.log
//
// Attach to the RUNNING app (spawning with -f makes the emulator too slow and
// the device page hits "App not responding"), then open the robot's page.
// Logs, as `send()` messages:
//   * every ThingP2PSDK JNI call (init, connectV3 with the cloud RTC config,
//     setSignaling = signalling received, sendMessageThroughMqtt = signalling
//     sent (first arg true = LAN cmd 0x20, false = MQTT), sendAuthorizationInfo,
//     onHttpRequest/setHttpResponse, session state changes);
//   * the file-transfer JNI (createP2pFileTransfer, queryAlbumFile,
//     startDownloadFiles, ...) and its listener callbacks;
//   * the decoded payload handed to the React Native map (SweeperP2PBean);
//   * P2PMQTTServiceManager messages.
// The SDP offers/answers in the log contain the session AES key
// (a=aes-key:...) needed by decode_pcap.py. The log also contains the
// authorization hash and cloud tokens: keep it private.

function hex(b,off,len){ if(!b) return null; var n=Math.min(len===undefined?b.length:len, 65536); var s=''; for(var i=0;i<n;i++){var v=(b[(off||0)+i]&0xff).toString(16); s+=(v.length<2?'0':'')+v;} return s; }
function hexmem(p,n){ var u=new Uint8Array(p.readByteArray(n)); var s=''; for(var i=0;i<u.length;i++){ s+=(u[i]<16?'0':'')+u[i].toString(16);} return s; }
function log(o){ o.t=Date.now(); send(o); }
function str(x){ return x===null||x===undefined?null:''+x; }
function hookAll(clsName, skip){
  var C; try{ C=Java.use(clsName);}catch(e){ log({err:'use '+clsName+' '+e}); return; }
  C.class.getDeclaredMethods().forEach(function(m){
    var name=m.getName(); if(skip && skip.indexOf(name)>=0) return;
    try{ C[name].overloads.forEach(function(ov){ if(ov._hooked) return; ov._hooked=1; ov.implementation=function(){ var a=[].slice.call(arguments).map(str); var r=ov.apply(this,arguments); log({c:clsName.split('.').pop(),f:name,a:a,r:str(r)}); return r; }; }); }catch(e){}
  });
}
var hookedListeners={};
function hookListener(obj){
  var cn=obj.$className; if(hookedListeners[cn]) return; hookedListeners[cn]=1;
  var L=Java.use(cn); var BB=Java.use('java.nio.ByteBuffer');
  log({f:'listener-class',c:cn});
  L.class.getDeclaredMethods().forEach(function(m){
    var name=m.getName();
    if(name==='onStreamRecved'){
      L.onStreamRecved.overloads.forEach(function(ov){ ov.implementation=function(){
        var a=[].slice.call(arguments); var arr=null;
        try{ var env=Java.vm.getEnv(); var vt=env.handle.readPointer(); var gA=new NativeFunction(vt.add(230*Process.pointerSize).readPointer(),'pointer',['pointer','pointer']); var gC=new NativeFunction(vt.add(231*Process.pointerSize).readPointer(),'int64',['pointer','pointer']); var addr=gA(env.handle,a[6].$h); var cap=Number(gC(env.handle,a[6].$h)); var n=Math.min(cap, 262144); arr=addr.isNull()?'NONDIRECT cap='+cap:hexmem(addr,n);}catch(e){arr='ERR '+e;}
        log({f:'onStreamRecved',a:[a[0],a[1],a[2],str(a[3]),a[4],a[5],null,a[7],a[8]],d:arr});
        return ov.apply(this,arguments); }; });
    } else if(/^on/.test(name)) {
      L[name].overloads.forEach(function(ov){ ov.implementation=function(){ var a=[].slice.call(arguments).map(str); log({c:'Listener',f:name,a:a}); return ov.apply(this,arguments); }; });
    }
  });
}
Java.perform(function(){
  hookAll('com.thingclips.smart.p2p.p2psdk.ThingP2PSDK',['recvData','sendData','sendNativeLog','sendApmLog','sendFullLinkLog']);
  var J=Java.use('com.thingclips.smart.p2pfiletrans.jni.ThingP2pFileTransSDKJni');
  J.createP2pFileTransfer.implementation=function(s,l){ var r=this.createP2pFileTransfer(s,l); log({c:'FTJni',f:'createP2pFileTransfer',a:[str(s),l.$className],r:str(r)}); try{hookListener(l);}catch(e){log({err:'hl '+e});} return r; };
  hookAll('com.thingclips.smart.p2pfiletrans.jni.ThingP2pFileTransSDKJni',['createP2pFileTransfer']);
  try{ var B=Java.use('com.thingclips.smart.sweepe.p2p.bean.SweeperP2PBean'); B.setData.implementation=function(d){ log({f:'Bean.setData',d:str(d)}); return this.setData(d); }; B.setType.implementation=function(t){ log({f:'Bean.setType',type:t}); return this.setType(t);} }catch(e){log({err:'bean '+e});}
  try{ var Q=Java.use('com.thingclips.smart.p2p.utils.P2PMQTTServiceManager'); Q.sendMessage.implementation=function(a,b,c,d){ log({f:'mqtt.sendMessage',a:[str(a),str(b),str(c),d]}); return this.sendMessage(a,b,c,d);}; Q.handleMqttAnswer.implementation=function(a,m){ log({f:'mqtt.answer',a:[str(a),str(m)]}); return this.handleMqttAnswer(a,m);} }catch(e){log({err:'mqtt '+e});}
  log({f:'hooks-ready'});
});
