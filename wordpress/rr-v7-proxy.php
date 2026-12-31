<?php
/**
 * Plugin Name: V7 secure consultation proxy (configurable shop)
 * Description: Preserves V7 chat history, product references and opted-in callback. Requires private configuration.
 * Version: 0.2.0
 */
if (!defined('ABSPATH')) exit;
add_action('rest_api_init', function () {
    foreach (array('chat','callback') as $action) {
        register_rest_route('rr-v7/v1', '/'.$action, array(
            'methods'=>'POST',
            'permission_callback'=>function($request) {
                if (!defined('RR_AI_PROXY_SECRET') || strlen(RR_AI_PROXY_SECRET)<32 || !defined('RR_AI_SERVER_URL')) return new WP_Error('unavailable','Unavailable',array('status'=>503));
                $origin=defined('RR_AI_STORE_ORIGIN') ? RR_AI_STORE_ORIGIN : 'https://rozumni-rechi.com.ua';
                if (!is_string($origin) || !preg_match('~^https://(?:[a-z0-9-]+\.)+[a-z]{2,63}$~D',$origin) || $request->get_header('origin')!==$origin) return new WP_Error('origin','Forbidden',array('status'=>403));
                return true;
            },
            'callback'=>function($request) use ($action) {
                $body=$request->get_body();
                if (strlen($body)>49152) return new WP_Error('size','Request too large',array('status'=>413));
                $obj=json_decode($body,true);
                if (!is_array($obj)) return new WP_Error('invalid','Invalid request',array('status'=>400));
                if ($action==='chat') {
                    if (array_diff(array_keys($obj),array('message','history','state','current_product')) || !isset($obj['message']) || !is_string($obj['message']) || trim($obj['message'])==='') return new WP_Error('invalid','Invalid message',array('status'=>400));
                } else {
                    if (!defined('RR_AI_CALLBACK_ENABLED') || RR_AI_CALLBACK_ENABLED!==true) return new WP_Error('unavailable','Callback not enabled',array('status'=>503));
                    if (count($obj)!==2 || !isset($obj['phone'],$obj['consent']) || !is_string($obj['phone']) || $obj['consent']!==true) return new WP_Error('consent','Explicit consent required',array('status'=>400));
                }
                $base=untrailingslashit(RR_AI_SERVER_URL);
                if (!preg_match('~^https://[a-z0-9-]+\.onrender\.com$~D',$base)) return new WP_Error('config','Unavailable',array('status'=>503));
                $ip=$_SERVER['REMOTE_ADDR']??'';
                if (!filter_var($ip,FILTER_VALIDATE_IP)) return new WP_Error('ip','Unavailable',array('status'=>503));
                $client=hash_hmac('sha256',$ip,RR_AI_PROXY_SECRET);
                $ts=(string)time(); $nonce=bin2hex(random_bytes(16)); $path='/api/'.$action;
                $sig=hash_hmac('sha256',implode("\n",array('POST',$path,$ts,$nonce,$client,hash('sha256',$body))),RR_AI_PROXY_SECRET);
                $result=wp_safe_remote_post($base.$path,array('timeout'=>75,'redirection'=>0,'limit_response_size'=>65536,'headers'=>array('Content-Type'=>'application/json','X-RR-Time'=>$ts,'X-RR-Nonce'=>$nonce,'X-RR-Client'=>$client,'X-RR-Signature'=>$sig),'body'=>$body));
                if (is_wp_error($result)) return new WP_Error('backend','Temporarily unavailable',array('status'=>503));
                $status=wp_remote_retrieve_response_code($result);
                $data=json_decode(wp_remote_retrieve_body($result),true);
                if (!is_array($data) || !in_array($status,array(200,400,401,408,413,415,429,503),true)) return new WP_Error('backend','Temporarily unavailable',array('status'=>503));
                $out=new WP_REST_Response($data,$status);$out->header('Cache-Control','no-store');
                if ($status===429) $out->header('Retry-After','60');
                return $out;
            }
        ));
    }
});
