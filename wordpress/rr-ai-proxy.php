<?php
/**
 * Plugin Name: Rozumni Rechi AI secure proxy (staging)
 * Description: Server-side signed proxy; no secrets in JavaScript. Requires configuration in wp-config.php.
 * Version: 0.1.0
 */
if (!defined('ABSPATH')) exit;
add_action('rest_api_init', function () {
    register_rest_route('rr-ai/v1', '/chat', array(
        'methods' => 'POST',
        'permission_callback' => function ($request) {
            if (!defined('RR_AI_PROXY_SECRET') || strlen(RR_AI_PROXY_SECRET) < 32 || !defined('RR_AI_SERVER_URL')) return new WP_Error('unavailable', 'Unavailable', array('status'=>503));
            // Origin is a CSRF defense, NOT authentication or bot protection.
            if ($request->get_header('origin') !== 'https://rozumni-rechi.com.ua') return new WP_Error('origin', 'Forbidden', array('status'=>403));
            return true;
        },
        'callback' => function ($request) {
            $raw = $request->get_body();
            if (strlen($raw)>8192) return new WP_Error('size','Request too large',array('status'=>413));
            $obj = json_decode($raw, true);
            if (!is_array($obj) || count($obj)!==1 || !isset($obj['message']) || !is_string($obj['message']) || strlen($obj['message'])>3200 || trim($obj['message'])==='') return new WP_Error('invalid','Invalid message',array('status'=>400));
            $base = untrailingslashit(RR_AI_SERVER_URL);
            if (!preg_match('~^https://[a-z0-9-]+\.onrender\.com$~D', $base)) return new WP_Error('config','Unavailable',array('status'=>503));
            // Never trust X-Forwarded-For from the visitor. Verify proxy setup before launch.
            $ip = $_SERVER['REMOTE_ADDR'] ?? '';
            if (!filter_var($ip,FILTER_VALIDATE_IP)) return new WP_Error('ip','Unavailable',array('status'=>503));
            $client = hash_hmac('sha256', $ip, RR_AI_PROXY_SECRET);
            $body = wp_json_encode(array('message'=>trim($obj['message'])), JSON_UNESCAPED_UNICODE);
            $ts = (string)time(); $nonce = bin2hex(random_bytes(16));
            $sig = hash_hmac('sha256', implode("\n",array('POST','/api/chat',$ts,$nonce,$client,hash('sha256',$body))), RR_AI_PROXY_SECRET);
            $result = wp_safe_remote_post($base.'/api/chat',array('timeout'=>35,'redirection'=>0,'limit_response_size'=>65536,'headers'=>array('Content-Type'=>'application/json','X-RR-Time'=>$ts,'X-RR-Nonce'=>$nonce,'X-RR-Client'=>$client,'X-RR-Signature'=>$sig),'body'=>$body));
            if (is_wp_error($result)) return new WP_Error('backend','Temporarily unavailable',array('status'=>503));
            $status=wp_remote_retrieve_response_code($result);
            $data=json_decode(wp_remote_retrieve_body($result),true);
            if (!is_array($data) || !in_array($status,array(200,400,413,429,503),true)) return new WP_Error('backend','Temporarily unavailable',array('status'=>503));
            $out=new WP_REST_Response($data,$status); $out->header('Cache-Control','no-store');
            if ($status===429) $out->header('Retry-After','60');
            return $out;
        }
    ));
});
