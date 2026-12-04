<?php
declare(strict_types=1);
ini_set('display_errors','0');
header('Content-Type: application/json; charset=UTF-8');
header('Cache-Control: no-store');
header('X-Content-Type-Options: nosniff');
header('X-Robots-Tag: noindex, nofollow');
function stop(int $status,string $message):void {
    http_response_code($status); echo json_encode(['error'=>$message]); exit;
}
if (($_SERVER['HTTPS']??'')!=='on') stop(400,'HTTPS_REQUIRED');
if (($_SERVER['HTTP_HOST']??'')!=='www.happihelp.com') stop(403,'HOST_REJECTED');
if (($_SERVER['REQUEST_METHOD']??'')!=='POST' ||
    ($_SERVER['REQUEST_URI']??'')!=='/livingwater-android-pilot/v1/app') stop(404,'NOT_FOUND');
if (!str_starts_with(strtolower($_SERVER['CONTENT_TYPE']??''),'application/json')) stop(415,'JSON_REQUIRED');
$auth=$_SERVER['HTTP_AUTHORIZATION']??'';
if (!preg_match('/^Bearer [A-Za-z0-9_-]{40,240}$/D',$auth)) stop(401,'PILOT_AUTH_REQUIRED');
$base=dirname(__DIR__,3).'/.livingwater-android-pilot';
$script=$base.'/runtime/backend/dispatch.py';
if (!is_file($script) || is_link($script)) stop(503,'PILOT_UNAVAILABLE');
$body=file_get_contents('php://input',false,null,0,24001);
if ($body===false || strlen($body)>24000) stop(413,'REQUEST_TOO_LARGE');
$request=json_decode($body,false,25);
if (!is_object($request) || json_last_error()!==JSON_ERROR_NONE) stop(400,'REQUEST_INVALID');
$input=json_encode(['authorization'=>$auth,'request'=>$request],JSON_INVALID_UTF8_SUBSTITUTE);
$p=proc_open(['timeout','45s','python3',$script],[0=>['pipe','r'],1=>['pipe','w'],2=>['file','/dev/null','w']],$pipes,$base,['PATH'=>'/usr/local/bin:/usr/bin:/bin','PYTHONDONTWRITEBYTECODE'=>'1']);
if (!is_resource($p)) stop(503,'PILOT_UNAVAILABLE');
$written=0;
while ($written<strlen($input)) {
    $n=fwrite($pipes[0],substr($input,$written));
    if ($n===false || $n===0) { fclose($pipes[0]); proc_terminate($p); proc_close($p); stop(503,'PILOT_UNAVAILABLE'); }
    $written+=$n;
}
fclose($pipes[0]);
$out=stream_get_contents($pipes[1],524289);
fclose($pipes[1]);
$status=proc_close($p);
if ($status!==0 || !is_string($out) || strlen($out)>524288) stop(503,'PILOT_UNAVAILABLE');
$res=json_decode($out,true);
if (!is_array($res) || !in_array($res['status']??0,[200,400,401,403,404,409,429,502,503],true) || !is_array($res['body']??null)) stop(503,'PILOT_UNAVAILABLE');
http_response_code($res['status']);echo json_encode($res['body'],JSON_UNESCAPED_UNICODE);
