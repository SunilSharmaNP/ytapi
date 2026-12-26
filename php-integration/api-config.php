<?php
declare(strict_types=1);

// Prevent direct browser execution
if (realpath(__FILE__) === realpath($_SERVER['SCRIPT_FILENAME'] ?? '')) {
    http_response_code(403);
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode([
        'success' => false,
        'error' => ['code' => 'FORBIDDEN', 'message' => 'Direct access is not allowed.'],
    ]);
    exit;
}

/**
 * Optional: place a file OUTSIDE public_html (e.g., /home/<user>/ssytdl_secrets.php)
 * that returns ['api_base_url' => 'https://your-app.herokuapp.com', 'api_key' => '...'].
 * Never hardcode secrets inside web-accessible directories.
 */
$externalSecrets = [];
$externalSecretPath = dirname(__DIR__, 2) . '/ssytdl_secrets.php';
if (is_file($externalSecretPath) && is_readable($externalSecretPath)) {
    $loaded = require $externalSecretPath;
    if (is_array($loaded)) {
        $externalSecrets = $loaded;
    }
}

$apiBaseUrl = getenv('SSYTDL_API_BASE_URL');
if ($apiBaseUrl === false || trim($apiBaseUrl) === '') {
    $apiBaseUrl = (string)($externalSecrets['api_base_url'] ?? '');
}

$apiKey = getenv('SSYTDL_PRIVATE_API_KEY');
if ($apiKey === false || trim($apiKey) === '') {
    $apiKey = (string)($externalSecrets['api_key'] ?? '');
}

return [
    'api_base_url' => rtrim(trim($apiBaseUrl), '/'),
    'api_key' => trim($apiKey),
    'connect_timeout' => 10,
    'request_timeout' => 60,
    'download_timeout' => 300,
    'verify_tls' => true,
    'max_upload_bytes' => 100 * 1024 * 1024,
];
