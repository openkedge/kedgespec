@id("gateway-restart")
permit(principal == User::"sre", action == Action::"restart", resource == Instance::"primary")
when { context.unhealthy };

@id("gateway-failover")
permit(principal == User::"sre", action == Action::"failover", resource == Instance::"primary")
when { context.unhealthy };

@id("gateway-protect-data")
forbid(principal == User::"sre", action == Action::"delete", resource == Instance::"primary");
