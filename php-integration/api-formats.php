<?php
declare(strict_types=1);

require_once __DIR__ . '/api-client.php';

if ($_SERVER['REQUEST_METHOD'] !== 'POST') {
    SSYtDlApiClient::sendJsonError(405, 'METHOD_NOT_ALLOWED', 'Only POST requests are allowed.');
    exit;
}

$input = SSYtDlApiClient::readJsonInput() ?? $_POST;
$url = isset($input['url']) ? trim((string)$input['url']) : '';
if ($url === '' || !filter_var($url, FILTER_VALIDATE_URL)) {
    SSYtDlApiClient::sendJsonError(400, 'INVALID_URL', 'Please provide a valid YouTube URL.');
    exit;
}

$authConfirmed = filter_var($input['authorization_confirmed'] ?? false, FILTER_VALIDATE_BOOLEAN);

$client = new SSYtDlApiClient();
$result = $client->requestJson('POST', '/api/v1/youtube/formats', [
    'url' => $url,
    'authorization_confirmed' => $authConfirmed,
]);
SSYtDlApiClient::sendJson($result['status'], $result['body']);
