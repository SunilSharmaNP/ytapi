<?php
declare(strict_types=1);

require_once __DIR__ . '/api-client.php';

if ($_SERVER['REQUEST_METHOD'] !== 'GET') {
    SSYtDlApiClient::sendJsonError(405, 'METHOD_NOT_ALLOWED', 'Only GET requests are allowed.');
    exit;
}

$jobId = strtolower(trim((string)($_GET['job_id'] ?? '')));
if (!preg_match('/^[a-f0-9]{32}$/', $jobId)) {
    SSYtDlApiClient::sendJsonError(404, 'JOB_NOT_FOUND', 'The requested job was not found.');
    exit;
}

$client = new SSYtDlApiClient();
$result = $client->requestJson('GET', '/api/v1/jobs/' . $jobId);
SSYtDlApiClient::sendJson($result['status'], $result['body']);
