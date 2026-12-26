<?php
declare(strict_types=1);

if (realpath(__FILE__) === realpath($_SERVER['SCRIPT_FILENAME'] ?? '')) {
    http_response_code(403);
    exit;
}

final class SSYtDlApiClient
{
    /** @var array<string, mixed> */
    private array $config;

    public function __construct(?array $config = null)
    {
        $this->config = $config ?? require __DIR__ . '/api-config.php';
    }

    public function isConfigured(): bool
    {
        return !empty($this->config['api_base_url']) && !empty($this->config['api_key']);
    }

    /**
     * Derive a non-reversible per-visitor job owner ID from the PHP session.
     * Never sends raw session cookies or secrets to the backend.
     */
    public function deriveOwnerId(): string
    {
        if (session_status() !== PHP_SESSION_ACTIVE) {
            @session_start([
                'cookie_httponly' => true,
                'cookie_samesite' => 'Lax',
                'cookie_secure' => (!empty($_SERVER['HTTPS']) && $_SERVER['HTTPS'] !== 'off'),
            ]);
        }
        $sessionId = session_id() ?: 'anonymous';
        return hash_hmac('sha256', $sessionId, (string)$this->config['api_key']);
    }

    /**
     * @param array<string, mixed>|null $jsonBody
     * @return array{status: int, body: array<string, mixed>}
     */
    public function requestJson(string $method, string $path, ?array $jsonBody = null): array
    {
        if (!$this->isConfigured()) {
            return $this->errorEnvelope(503, 'CONFIGURATION_ERROR', 'Private API is not configured.');
        }

        $url = $this->config['api_base_url'] . $path;
        $ch = curl_init($url);
        if ($ch === false) {
            return $this->errorEnvelope(502, 'PROCESSING_FAILED', 'Unable to initialize API client.');
        }

        $headers = [
            'Accept: application/json',
            'X-API-Key: ' . $this->config['api_key'],
            'X-Owner-Id: ' . $this->deriveOwnerId(),
        ];

        $opts = [
            CURLOPT_CUSTOMREQUEST => strtoupper($method),
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_CONNECTTIMEOUT => (int)$this->config['connect_timeout'],
            CURLOPT_TIMEOUT => (int)$this->config['request_timeout'],
            CURLOPT_FOLLOWLOCATION => false,
            CURLOPT_SSL_VERIFYPEER => (bool)$this->config['verify_tls'],
            CURLOPT_SSL_VERIFYHOST => $this->config['verify_tls'] ? 2 : 0,
        ];

        if ($jsonBody !== null) {
            $encoded = json_encode($jsonBody);
            if ($encoded === false) {
                curl_close($ch);
                return $this->errorEnvelope(400, 'VALIDATION_ERROR', 'Invalid request payload.');
            }
            $headers[] = 'Content-Type: application/json';
            $opts[CURLOPT_POSTFIELDS] = $encoded;
        }

        $opts[CURLOPT_HTTPHEADER] = $headers;
        curl_setopt_array($ch, $opts);

        $raw = curl_exec($ch);
        $curlErrNo = curl_errno($ch);
        $httpStatus = (int)curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
        curl_close($ch);

        if ($raw === false || $curlErrNo !== 0) {
            return $this->errorEnvelope(503, 'PROCESSING_FAILED', 'Media processing service is temporarily unavailable.');
        }

        $decoded = json_decode($raw, true);
        if (!is_array($decoded)) {
            return $this->errorEnvelope(502, 'PROCESSING_FAILED', 'Received an invalid response from the media API.');
        }

        return [
            'status' => $httpStatus > 0 ? $httpStatus : 502,
            'body' => $decoded,
        ];
    }

    /**
     * Forward multipart file upload to the private API without exposing secrets.
     *
     * @param array<string, mixed> $postFields
     * @return array{status: int, body: array<string, mixed>}
     */
    public function requestMultipart(string $path, array $postFields): array
    {
        if (!$this->isConfigured()) {
            return $this->errorEnvelope(503, 'CONFIGURATION_ERROR', 'Private API is not configured.');
        }

        $url = $this->config['api_base_url'] . $path;
        $ch = curl_init($url);
        if ($ch === false) {
            return $this->errorEnvelope(502, 'PROCESSING_FAILED', 'Unable to initialize API client.');
        }

        $headers = [
            'Accept: application/json',
            'X-API-Key: ' . $this->config['api_key'],
            'X-Owner-Id: ' . $this->deriveOwnerId(),
        ];

        curl_setopt_array($ch, [
            CURLOPT_POST => true,
            CURLOPT_POSTFIELDS => $postFields,
            CURLOPT_HTTPHEADER => $headers,
            CURLOPT_RETURNTRANSFER => true,
            CURLOPT_CONNECTTIMEOUT => (int)$this->config['connect_timeout'],
            CURLOPT_TIMEOUT => (int)$this->config['download_timeout'],
            CURLOPT_FOLLOWLOCATION => false,
            CURLOPT_SSL_VERIFYPEER => (bool)$this->config['verify_tls'],
            CURLOPT_SSL_VERIFYHOST => $this->config['verify_tls'] ? 2 : 0,
        ]);

        $raw = curl_exec($ch);
        $curlErrNo = curl_errno($ch);
        $httpStatus = (int)curl_getinfo($ch, CURLINFO_RESPONSE_CODE);
        curl_close($ch);

        if ($raw === false || $curlErrNo !== 0) {
            return $this->errorEnvelope(503, 'PROCESSING_FAILED', 'Unable to submit media job at this time.');
        }

        $decoded = json_decode($raw, true);
        if (!is_array($decoded)) {
            return $this->errorEnvelope(502, 'PROCESSING_FAILED', 'Received an invalid response from the media API.');
        }

        return [
            'status' => $httpStatus > 0 ? $httpStatus : 502,
            'body' => $decoded,
        ];
    }

    /**
     * Stream a completed job file straight to the browser with Range support.
     */
    public function streamJobFile(string $jobId): void
    {
        if (!$this->isConfigured()) {
            self::sendJsonError(503, 'CONFIGURATION_ERROR', 'Private API is not configured.');
            return;
        }

        if (!preg_match('/^[a-f0-9]{32}$/', $jobId)) {
            self::sendJsonError(404, 'JOB_NOT_FOUND', 'The requested job was not found.');
            return;
        }

        $url = $this->config['api_base_url'] . '/api/v1/jobs/' . $jobId . '/file';
        $ch = curl_init($url);
        if ($ch === false) {
            self::sendJsonError(502, 'PROCESSING_FAILED', 'Unable to initialize download stream.');
            return;
        }

        $headers = [
            'X-API-Key: ' . $this->config['api_key'],
            'X-Owner-Id: ' . $this->deriveOwnerId(),
        ];

        $range = $_SERVER['HTTP_RANGE'] ?? '';
        if ($range !== '' && preg_match('/^bytes=\d*-\d*$/', trim($range))) {
            $headers[] = 'Range: ' . trim($range);
        }

        $forwardHeaders = [
            'content-type',
            'content-length',
            'content-range',
            'accept-ranges',
            'content-disposition',
        ];
        $statusCode = 200;
        $headersSent = false;
        $errorBuffer = '';

        curl_setopt_array($ch, [
            CURLOPT_HTTPGET => true,
            CURLOPT_HTTPHEADER => $headers,
            CURLOPT_RETURNTRANSFER => false,
            CURLOPT_FOLLOWLOCATION => false,
            CURLOPT_CONNECTTIMEOUT => (int)$this->config['connect_timeout'],
            CURLOPT_TIMEOUT => (int)$this->config['download_timeout'],
            CURLOPT_SSL_VERIFYPEER => (bool)$this->config['verify_tls'],
            CURLOPT_SSL_VERIFYHOST => $this->config['verify_tls'] ? 2 : 0,
            CURLOPT_HEADERFUNCTION => static function ($curl, string $headerLine) use (&$statusCode, $forwardHeaders): int {
                $len = strlen($headerLine);
                if (preg_match('/^HTTP\/\S+\s+(\d{3})/', $headerLine, $m)) {
                    $statusCode = (int)$m[1];
                    return $len;
                }
                $parts = explode(':', $headerLine, 2);
                if (count($parts) === 2) {
                    $name = strtolower(trim($parts[0]));
                    $val = trim($parts[1]);
                    if (in_array($name, $forwardHeaders, true) && $statusCode >= 200 && $statusCode < 300) {
                        header($parts[0] . ': ' . $val);
                    }
                }
                return $len;
            },
            CURLOPT_WRITEFUNCTION => static function ($curl, string $chunk) use (&$statusCode, &$headersSent, &$errorBuffer): int {
                if ($statusCode >= 400) {
                    if (strlen($errorBuffer) < 8192) {
                        $errorBuffer .= $chunk;
                    }
                    return strlen($chunk);
                }
                if (!$headersSent) {
                    http_response_code($statusCode);
                    header('X-Content-Type-Options: nosniff');
                    $headersSent = true;
                }
                echo $chunk;
                if (ob_get_level() > 0) {
                    @ob_flush();
                }
                flush();
                return strlen($chunk);
            },
        ]);

        $ok = curl_exec($ch);
        $errNo = curl_errno($ch);
        curl_close($ch);

        if ($ok === false || $errNo !== 0) {
            if (!$headersSent) {
                self::sendJsonError(503, 'PROCESSING_FAILED', 'Unable to stream file at this time.');
            }
            return;
        }

        if ($statusCode >= 400 && !$headersSent) {
            $decoded = json_decode($errorBuffer, true);
            if (is_array($decoded) && isset($decoded['error']['code'], $decoded['error']['message'])) {
                http_response_code($statusCode);
                header('Content-Type: application/json; charset=utf-8');
                echo json_encode($decoded);
                return;
            }
            self::sendJsonError($statusCode, 'PROCESSING_FAILED', 'Requested file could not be downloaded.');
        }
    }

    /**
     * @return array{status: int, body: array<string, mixed>}
     */
    private function errorEnvelope(int $status, string $code, string $message): array
    {
        return [
            'status' => $status,
            'body' => [
                'success' => false,
                'error' => ['code' => $code, 'message' => $message],
            ],
        ];
    }

    /**
     * @param array<string, mixed> $body
     */
    public static function sendJson(int $status, array $body): void
    {
        http_response_code($status);
        header('Content-Type: application/json; charset=utf-8');
        header('Cache-Control: no-store');
        header('X-Content-Type-Options: nosniff');
        echo json_encode($body);
    }

    public static function sendJsonError(int $status, string $code, string $message): void
    {
        self::sendJson($status, [
            'success' => false,
            'error' => ['code' => $code, 'message' => $message],
        ]);
    }

    /**
     * @return array<string, mixed>|null
     */
    public static function readJsonInput(): ?array
    {
        $raw = file_get_contents('php://input');
        if ($raw === false || trim($raw) === '') {
            return null;
        }
        $decoded = json_decode($raw, true);
        return is_array($decoded) ? $decoded : null;
    }

    public function getMaxUploadBytes(): int
    {
        return (int)($this->config['max_upload_bytes'] ?? (100 * 1024 * 1024));
    }
}
