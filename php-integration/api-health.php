<?php
declare(strict_types=1);

require_once __DIR__ . '/api-client.php';

if ($_SERVER['REQUEST_METHOD'] !== 'GET') {
    SSYtDlApiClient::sendJsonError(405, 'METHOD_NOT_ALLOWED', 'Only GET requests are allowed.');
    exit;
}

$client = new SSYtDlApiClient();
$result = $client->requestJson('GET', '/api/v1/health');
SSYtDlApiClient::sendJson($result['status'], $result['body']);
