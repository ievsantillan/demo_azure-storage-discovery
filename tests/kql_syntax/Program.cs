using Kusto.Language;

var query = Console.In.ReadToEnd();
if (string.IsNullOrWhiteSpace(query))
{
    Console.Error.WriteLine("The query is empty.");
    return 1;
}

var diagnostics = KustoCode.Parse(query).GetDiagnostics();
foreach (var diagnostic in diagnostics)
{
    Console.Error.WriteLine($"{diagnostic.Code}: {diagnostic.Message}");
}

return diagnostics.Count == 0 ? 0 : 1;
