// This fixture is loaded only by go test -overlay. It does not alter CPA.
package management

import (
	"net/http/httptest"
	"os"
	"os/exec"
	"testing"

	"github.com/gin-gonic/gin"
	"github.com/router-for-me/CLIProxyAPI/v8/internal/auth/codex"
	"github.com/router-for-me/CLIProxyAPI/v8/internal/config"
)

type desktopTestService struct{ fakeCodexOAuthService }

func (s *desktopTestService) GenerateAuthURL(state string, pkce *codex.PKCECodes) (string, error) {
	return codex.NewCodexAuth(nil).GenerateAuthURL(state, pkce)
}

func TestDesktopClientRoundTrip(t *testing.T) {
	original := newCodexOAuthService
	newCodexOAuthService = func(*config.Config) codexOAuthService { return &desktopTestService{} }
	t.Cleanup(func() { newCodexOAuthService = original })
	h := NewHandlerWithoutConfigFilePath(&config.Config{AuthDir: t.TempDir()}, nil)
	r := gin.New()
	r.POST("/v8/management/oauth/callback", h.PostOAuthCallbackV8)
	r.Use(func(c *gin.Context) {
		if c.GetHeader("Authorization") != "Bearer local-test" {
			c.AbortWithStatus(401)
			return
		}
		c.Set(ConfigV8ContextKey, true)
		c.Next()
	})
	r.GET("/v8/management/credentials", h.ListAuthFiles)
	r.POST("/v8/management/oauth/auth-url", h.StartOAuthV8)
	r.GET("/v8/management/oauth/status", h.GetAuthStatus)
	r.DELETE("/v8/management/oauth/session", h.CancelAuthSession)
	server := httptest.NewServer(r)
	defer server.Close()
	cmd := exec.Command(os.Getenv("MANAGER_PYTHON"), "tests/test_integration.py", server.URL)
	cmd.Dir = os.Getenv("MANAGER_ROOT")
	if output, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("desktop client failed: %v\n%s", err, output)
	}
}
